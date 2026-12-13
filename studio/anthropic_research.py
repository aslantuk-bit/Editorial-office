"""Native Anthropic Messages adapter for editorial JSON and hosted web research."""
import http.client
import json
import os
import re
from contextlib import closing
from datetime import datetime, timezone
from time import monotonic
from urllib.parse import urlsplit

from .cloud_research import DEADLINE, MAX_RESPONSE_BYTES, SEARCH_INSTRUCTIONS, _add_source, _invalid_json_constant
from .model import ModelError
from .network import request_deadline
from .tls import tls_context

HOST = "api.anthropic.com"
MAX_SEARCHES = 4
SEARCH_MAX_TOKENS = 8192
COMPLETE_MAX_TOKENS = 20000
COMPLETE_EFFORT = "medium"
THINKING_BLOCKS = ("thinking", "redacted_thinking")


def _parse_json(raw):
    try:
        value = json.loads(raw, parse_constant=_invalid_json_constant)
    except (ValueError, RecursionError):
        raise ModelError("Claude вернул некорректный JSON. Уточните задание и повторите запрос.") from None
    if not isinstance(value, dict):
        raise ModelError("В ответе Claude ожидался объект JSON. Уточните задание.")
    return value


FENCE = re.compile(r"\A\s*```[A-Za-z]*[ \t]*\n?(.*?)\n?[ \t]*```\s*\Z", re.DOTALL)
MAX_MODEL_OUTPUT = 8000


def _loads_lenient(text):
    return json.loads(text, strict=False, parse_constant=_invalid_json_constant)


def _parse_answer(text):
    """Tolerant parse of the assistant text: plain, fenced, or one object amid prose."""
    value = None
    found = False
    try:
        value, found = _loads_lenient(text), True
    except (ValueError, RecursionError):
        pass
    if not found:
        fenced = FENCE.match(text)
        if fenced:
            try:
                value, found = _loads_lenient(fenced.group(1)), True
            except (ValueError, RecursionError):
                pass
    if not found:
        start = text.find("{")
        if start >= 0:
            decoder = json.JSONDecoder(strict=False, parse_constant=_invalid_json_constant)
            try:
                value, end = decoder.raw_decode(text, start)
                found = ("[" not in text[:start] and "{" not in text[:start]
                         and not any(c in text[end:] for c in "[]{}"))
            except (ValueError, RecursionError):
                pass
    if not found:
        raise ModelError("Claude вернул некорректный JSON. Уточните задание и повторите запрос.")
    if not isinstance(value, dict):
        raise ModelError("В ответе Claude ожидался объект JSON. Уточните задание.")
    return value


def _search_evidence(blocks, *, finished, limit=MAX_SEARCHES):
    calls = {}
    completed = set()
    hits = []
    summary = []
    for block in blocks:
        kind = block.get("type")
        if kind == "server_tool_use":
            call_id = block.get("id")
            args = block.get("input")
            if (block.get("name") != "web_search" or not isinstance(call_id, str) or not call_id
                    or call_id in calls or len(calls) >= limit or not isinstance(args, dict)):
                raise ModelError("Некорректный вызов инструмента или превышен лимит веб-поиска.")
            query = args.get("query")
            calls[call_id] = query.strip()[:1000] if isinstance(query, str) else ""
            summary.clear()
        elif kind == "web_search_tool_result":
            call_id = block.get("tool_use_id")
            results = block.get("content")
            if (not isinstance(call_id, str) or call_id not in calls or call_id in completed
                    or not isinstance(results, list)):
                raise ModelError("Инструмент веб-поиска вернул ошибку. Проверьте доступ к поиску и повторите запрос.")
            completed.add(call_id)
            hits.extend(hit for hit in results if isinstance(hit, dict) and hit.get("type") == "web_search_result")
            summary.clear()
        elif kind == "text" and isinstance(block.get("text"), str):
            summary.append(block)
        elif kind not in THINKING_BLOCKS:
            raise ModelError("Веб-поиск вернул неожиданный формат ответа. Повторите запрос.")
    if not calls:
        raise ModelError("Claude не запустил веб-поиск. Проверьте поддержку инструмента и уточните задание.")
    if not finished:
        return None
    if calls.keys() != completed or not hits:
        raise ModelError("Веб-поиск не вернул завершённых результатов. Уточните тему или исходную ссылку.")
    sources = {}
    for part in summary:
        citations = part.get("citations")
        if isinstance(citations, list):
            for citation in citations:
                if isinstance(citation, dict) and citation.get("type") == "web_search_result_location":
                    _add_source(sources, citation)
    for hit in hits:
        _add_source(sources, hit)
    if not sources:
        raise ModelError("Веб-поиск не вернул публичных источников. Уточните тему или исходную ссылку.")
    text = "".join(part["text"] for part in summary).strip()[:24000]
    if not text:
        raise ModelError("Веб-поиск вернул пустую сводку. Уточните задание.")
    return {"summary": text, "sources": list(sources.values()),
            "queries": list(dict.fromkeys(query for query in calls.values() if query)),
            "searched_at": datetime.now(timezone.utc).isoformat()}


class AnthropicResearchModel:
    def __init__(self, config, key_loader=None):
        self.config = dict(config)
        self.key_loader = key_loader
        self.call_count = 0
        self.last_model = None
        self.last_usage = None
        base = self.config.get("base_url")
        try:
            p = urlsplit(base)
            valid = (self.config.get("allow_external") is True and isinstance(base, str)
                     and not any(c.isspace() or ord(c) < 32 for c in base)
                     and p.scheme == "https" and p.netloc.lower() in (HOST, HOST + ":443")
                     and p.path in ("", "/", "/v1", "/v1/") and not p.query and not p.fragment)
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise ModelError("Для Claude выберите внешний профиль с адресом https://api.anthropic.com/v1.")
        if not isinstance(self.config.get("model"), str) or not self.config["model"].strip():
            raise ModelError("Укажите идентификатор модели Claude в настройках подключения.")

    @property
    def served_model(self):
        return self.last_model

    def _request(self, system, messages, *, expires, tools=None, schema=None, complete=False):
        self.last_model = self.last_usage = None
        request = {"model": self.config["model"],
                   "max_tokens": COMPLETE_MAX_TOKENS if complete else SEARCH_MAX_TOKENS,
                   "system": system, "messages": messages}
        output_config = {"effort": COMPLETE_EFFORT} if complete else {}
        if tools is not None:
            request.update(tools=tools, tool_choice={"type": "auto"})
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        if output_config:
            request["output_config"] = output_config
        try:
            key = (self.key_loader() if self.key_loader else
                   os.environ.get(self.config.get("key_env", "EDITORIAL_MODEL_KEY"), ""))
            headers = {"anthropic-version": "2023-06-01", "Content-Type": "application/json",
                       "Accept": "application/json"}
            if key:
                headers["x-api-key"] = key
            body = json.dumps(request, ensure_ascii=False).encode()
            remaining = expires - monotonic()
            if remaining <= 0:
                raise TimeoutError()
            with closing(http.client.HTTPSConnection(HOST, 443, timeout=remaining, context=tls_context())) as conn:
                self.call_count += 1
                with request_deadline(conn, remaining) as attach:
                    conn.request("POST", "/v1/messages", body=body, headers=headers)
                    response = conn.getresponse()
                    attach(response)
                    status = response.status
                    raw = response.read(MAX_RESPONSE_BYTES + 1) if status == 200 else b""
        except Exception:
            raise ModelError("Не удалось получить ответ Claude. Проверьте подключение и ключ.") from None
        if status != 200:
            hint = {400: "Проверьте модель и поддержку режима.", 401: "Проверьте ключ подключения.",
                    403: "Проверьте доступ ключа к модели.", 404: "Проверьте идентификатор модели.",
                    429: "Проверьте лимит запросов и квоту.", 529: "Сервис перегружен. Повторите позже."}
            raise ModelError(f"Claude вернул HTTP {status}. " + hint.get(status, "Проверьте доступность API."))
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ModelError("Ответ Claude слишком большой. Сузьте задание.")
        result = _parse_json(raw)
        blocks = result.get("content")
        if (result.get("type") != "message" or result.get("role") != "assistant" or result.get("error")
                or not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks)):
            raise ModelError("Неверный формат ответа Claude. Проверьте доступность Messages API.")
        model = result.get("model")
        self.last_model = model if isinstance(model, str) and model.strip() else None
        self.last_usage = result.get("usage") if isinstance(result.get("usage"), dict) else None
        return result

    def complete(self, messages, schema=None):
        instructions = []
        conversation = []
        for item in messages:
            role = item.get("role") if isinstance(item, dict) else None
            if role not in ("system", "user", "assistant") or not isinstance(item.get("content"), str):
                raise ModelError("Для Claude нужны текстовые сообщения пользователя, ассистента или системы.")
            if role == "system":
                instructions.append(item["content"])
            else:
                conversation.append({"role": role, "content": item["content"]})
        if schema is None:
            instructions.append("Верни только один корректный объект JSON без Markdown и комментариев.")
        result = self._request("\n\n".join(instructions), conversation, expires=monotonic() + DEADLINE,
                               schema=schema, complete=True)
        stop = result.get("stop_reason")
        if stop == "max_tokens":
            raise ModelError("Ответ Claude обрезан по лимиту длины. Ваш текст сохранён; "
                             "сузьте материал до нужных фрагментов и повторите.")
        if stop == "refusal":
            raise ModelError("Claude отказался выполнить это задание. Ваш текст сохранён; "
                             "уточните задание или выберите другую модель.")
        if stop != "end_turn":
            raise ModelError("Claude не завершил ответ. Уточните задание и повторите запрос.")
        parts = []
        for block in result["content"]:
            if block.get("type") in THINKING_BLOCKS:
                continue
            if block.get("type") != "text" or not isinstance(block.get("text"), str):
                raise ModelError("Claude не вернул запрошенный текст. Уточните задание.")
            parts.append(block["text"])
        text = "".join(parts)
        try:
            return _parse_answer(text)
        except ModelError as error:
            error.model_output = text[:MAX_MODEL_OUTPUT]
            raise

    def search(self, brief, title, url, *, gaps=None, max_searches=MAX_SEARCHES, deadline=DEADLINE):
        author_input = {"brief": brief, "title": title, "url": url, "gaps": gaps or []}
        messages = [{"role": "user", "content": json.dumps(author_input, ensure_ascii=False)}]
        tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches}]
        expires = monotonic() + deadline
        blocks = []
        for _ in range(2):
            result = self._request(SEARCH_INSTRUCTIONS, messages, expires=expires, tools=tools)
            reason = result.get("stop_reason")
            if reason not in ("end_turn", "pause_turn"):
                raise ModelError("Веб-поиск Claude не завершён. Уточните задание и повторите запрос.")
            blocks.extend(result["content"])
            evidence = _search_evidence(blocks, finished=reason == "end_turn", limit=max_searches)
            if evidence is not None:
                return evidence
            # Anthropic counts max_uses across this whole turn, including the continuation.
            messages.append({"role": "assistant", "content": result["content"]})
        raise ModelError("Веб-поиск Claude не завершился за два запроса. Сузьте тему и повторите запрос.")

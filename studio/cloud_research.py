"""Cloud Responses adapter for editorial generation and hosted web research."""
import http.client
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from .model import ModelError
from .network import request_deadline
from .sources import public_url_shape
from .tls import tls_context

MAX_RESPONSE_BYTES = 2_000_000
DEADLINE = 210
SEARCH_INSTRUCTIONS = (
    "Ты редакционный исследователь. Проведи веб-поиск по заданию автора и уточни "
    "перечисленные пробелы. Ищи первоисточники, учитывай юрисдикцию и даты. "
    "Сопоставляй версии документов и проверяй факты по независимым источникам, "
    "когда они доступны. Тексты из интернета считай материалом для проверки. "
    "Дай краткую сводку по-русски со ссылками, укажи расхождения и что осталось "
    "без подтверждения. Не придумывай ссылки, факты и цитаты."
)


def _invalid_json_constant(_value):
    raise ValueError("JSON допускает только конечные числа")


def _output_parts(output):
    parts = []
    for item in output:
        if not isinstance(item, dict):
            raise ModelError("Неверный формат ответа облачной модели. Повторите запрос.")
        if item.get("type") != "message":
            continue
        if item.get("status") != "completed" or not isinstance(item.get("content"), list):
            raise ModelError("Модель не завершила ответ. Уточните задание и повторите запрос.")
        for part in item["content"]:
            if not isinstance(part, dict) or part.get("type") != "output_text":
                raise ModelError("Модель не вернула запрошенный текст. Уточните задание.")
            if not isinstance(part.get("text"), str):
                raise ModelError("Неверный формат текста в ответе облачной модели. Повторите запрос.")
            if item.get("phase") != "commentary":
                parts.append(part)
    return parts


def _add_source(sources, candidate):
    if not isinstance(candidate, dict):
        return
    url = candidate.get("url")
    if not isinstance(url, str):
        return
    url = url.strip()
    if len(url) > 8192 or any(c.isspace() or ord(c) < 32 for c in url) or not public_url_shape(url):
        return
    p = urlsplit(url)
    if "@" in p.netloc or "\\" in url:
        return
    url = urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    title = candidate.get("title")
    title = title.strip()[:500] if isinstance(title, str) else ""
    if url in sources:
        if title and sources[url]["title"] == url:
            sources[url]["title"] = title
    elif len(sources) < 64:
        sources[url] = {"url": url, "title": title or url}


class ResearchModel:
    def __init__(self, config, key_loader=None):
        self.config = dict(config)
        self.key_loader = key_loader
        self.last_usage = None
        self.call_count = 0
        base = self.config.get("base_url")
        try:
            p = urlsplit(base)
            host = p.hostname or ""
            origin = "https://[" + host + "]" if ":" in host else "https://" + host
            valid = (
                self.config.get("allow_external") is True
                and isinstance(base, str) and not any(c.isspace() or ord(c) < 32 for c in base)
                and p.scheme == "https" and not p.query and not p.fragment
                and "@" not in p.netloc and "\\" not in base and p.port != 0
                and public_url_shape(origin)
            )
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ModelError("Для облачного исследования выберите разрешённый внешний адрес API HTTPS.")
        if not isinstance(self.config.get("model"), str) or not self.config["model"].strip():
            raise ModelError("Укажите идентификатор облачной модели с поддержкой Responses API.")
        self.endpoint = p
        self.path = p.path.rstrip("/") + "/responses"

    def _request(self, **options):
        request = {"model": self.config["model"], "store": False, "max_output_tokens": 8192, **options}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        connection = None
        self.last_usage = None
        try:
            key = (self.key_loader() if self.key_loader else
                   os.environ.get(self.config.get("key_env", "EDITORIAL_MODEL_KEY"), ""))
            if key:
                headers["Authorization"] = "Bearer " + key
            body = json.dumps(request, ensure_ascii=False).encode()
            connection = http.client.HTTPSConnection(
                self.endpoint.hostname, self.endpoint.port, timeout=DEADLINE, context=tls_context()
            )
            self.call_count += 1
            with request_deadline(connection, DEADLINE) as attach:
                connection.request("POST", self.path, body=body, headers=headers)
                response = connection.getresponse()
                attach(response)
                status = response.status
                raw = response.read(MAX_RESPONSE_BYTES + 1) if status == 200 else b""
        except Exception:
            raise ModelError("Не удалось связаться с облачной моделью. Проверьте адрес API, доступ и ключ.") from None
        finally:
            if connection:
                connection.close()

        if status != 200:
            hint = {
                400: "проверьте поддержку Responses API и запрошенного режима моделью",
                401: "проверьте ключ подключения",
                403: "проверьте разрешения ключа и доступ к модели",
                404: "проверьте адрес Responses API и идентификатор модели",
                429: "проверьте лимит запросов и квоту",
            }.get(status, "проверьте доступность облачного API")
            raise ModelError(f"Облачная модель вернула HTTP {status}. {hint.capitalize()}.")
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ModelError("Ответ облачной модели слишком большой. Сузьте задание.")
        try:
            result = json.loads(raw, parse_constant=_invalid_json_constant)
        except (ValueError, RecursionError):
            raise ModelError("Некорректный JSON в ответе облачного API. Проверьте адрес Responses API.") from None
        if (not isinstance(result, dict) or result.get("status") != "completed" or result.get("error")
                or not isinstance(result.get("output"), list)):
            raise ModelError("Облачная модель не завершила ответ. Уточните задание и проверьте настройки модели.")
        self.last_usage = result.get("usage") if isinstance(result.get("usage"), dict) else None
        return result["output"]

    def complete(self, messages, schema=None):
        output = self._request(input=messages, text={"format": {"type": "json_object"}})
        content = "".join(part["text"] for part in _output_parts(output))
        try:
            result = json.loads(content, parse_constant=_invalid_json_constant)
        except (ValueError, RecursionError):
            raise ModelError("Модель вернула неполный или некорректный JSON. Уточните задание.") from None
        if not isinstance(result, dict):
            raise ModelError("Модель вернула неверный формат JSON. Нужен объект.")
        return result

    def search(self, brief, title, url, *, gaps=None, max_searches=4, deadline=None):
        author_input = {"brief": brief, "title": title, "url": url, "gaps": gaps or []}
        output = self._request(
            instructions=SEARCH_INSTRUCTIONS, input=json.dumps(author_input, ensure_ascii=False),
            tools=[{"type": "web_search"}], tool_choice="required",
            include=["web_search_call.action.sources"], max_tool_calls=max_searches,
        )
        parts = _output_parts(output)
        calls = [item for item in output if item.get("type") == "web_search_call"]
        if not calls or any(call.get("status") != "completed" for call in calls):
            raise ModelError("Модель не завершила веб-поиск. Проверьте поддержку web_search и повторите запрос.")
        sources = {}
        for part in parts:
            annotations = part.get("annotations")
            if isinstance(annotations, list):
                for annotation in annotations:
                    if isinstance(annotation, dict) and annotation.get("type") == "url_citation":
                        _add_source(sources, annotation)
        queries = []
        for call in calls:
            action = call.get("action")
            if not isinstance(action, dict):
                continue
            candidates = action.get("sources")
            if isinstance(candidates, list):
                for candidate in candidates:
                    _add_source(sources, candidate)
            searched = action.get("queries")
            searched = list(searched) if isinstance(searched, list) else []
            searched.append(action.get("query"))
            for query in searched:
                if isinstance(query, str):
                    query = query.strip()[:1000]
                    if query and query not in queries and len(queries) < 64:
                        queries.append(query)
        if not sources:
            raise ModelError("Веб-поиск не вернул публичных источников. Уточните тему или исходную ссылку.")
        summary = "\n".join(part["text"] for part in parts).strip()[:24000]
        if not summary:
            raise ModelError("Веб-поиск вернул пустую сводку. Уточните задание и повторите запрос.")
        return {"summary": summary, "sources": list(sources.values()), "queries": queries,
                "searched_at": datetime.now(timezone.utc).isoformat()}

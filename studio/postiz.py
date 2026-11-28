"""Postiz Public API connection and text publication for an explicitly selected account."""
import hashlib
import http.client
import ipaddress
import json
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .credentials import Keychain
from .network import request_deadline
from .tls import tls_context

_SETTINGS = "postiz_connection"
_LOCK = threading.RLock()
_URL_ERROR = "Укажите полный адрес публичного API Postiz. Для удалённого сервера требуется HTTPS."


from .delivery import DeliveryUnknown, DeliveryRejected


def _base_url(value):
    if not isinstance(value, str) or len(value) > 2048 or not value:
        raise ValueError(_URL_ERROR)
    if not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c in '\\?#' for c in value):
        raise ValueError(_URL_ERROR)
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        raise ValueError(_URL_ERROR) from None
    if not host or url.scheme not in ("http", "https") or url.username is not None or port == 0:
        raise ValueError(_URL_ERROR)
    if url.scheme == "http" and host != "localhost":
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = False
        if not local:
            raise ValueError(_URL_ERROR)
    return value.rstrip("/")


def _validate_key(key):
    if not isinstance(key, str) or len(key) > 8192 or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError("Недопустимый формат ключа Postiz")
    return key


class PostizConnection:
    def __init__(self, store, secrets=None):
        self.store = store
        self.secrets = secrets if secrets is not None else Keychain()
        self.namespace = hashlib.sha256(str(Path(store.path).resolve()).encode()).hexdigest()[:24]

    def _record(self):
        return self.store.setting(_SETTINGS, {})

    def _prefix(self, url):
        endpoint = hashlib.sha256(url.encode()).hexdigest()[:24]
        return f"postiz-{self.namespace}-{endpoint}-"

    def _credential(self, record):
        reference = record.get("credential_id")
        prefix = self._prefix(record.get("base_url", ""))
        if isinstance(reference, str) and re.fullmatch(prefix + "[a-f0-9]{32}", reference):
            return reference
        return None

    def _pending(self, record):
        # A restored database may carry references belonging to another workspace.
        pattern = rf"postiz-{self.namespace}-[a-f0-9]{{24}}-[a-f0-9]{{32}}"
        active = self._credential(record)
        return [ref for ref in record.get("pending_cleanup", [])
                if isinstance(ref, str) and re.fullmatch(pattern, ref) and ref != active]

    def _finish_cleanup(self, record):
        pending = self._pending(record)
        if not pending:
            return self._public(record)
        remaining = []
        for ref in pending:
            try:
                self.secrets.delete(ref)
            except (ValueError, OSError):
                remaining.append(ref)
        if remaining != pending:
            cleaned = {**record, "pending_cleanup": remaining}
            try:
                self.store.set_setting(_SETTINGS, cleaned)
            except (sqlite3.Error, OSError):
                # The committed record still lists the refs. Keychain deletes are idempotent.
                return self._public(record)
            record = cleaned
        return self._public(record)

    def _public(self, record):
        url = record.get("base_url", "")
        credential = self._credential(record)
        binding = json.dumps([url, self.namespace, credential]).encode()
        public = {"base_url": url, "revision": hashlib.sha256(binding).hexdigest(),
                  "key_present": bool(credential), "configured": bool(url and credential)}
        if self._pending(record):
            public["warning"] = ("Очистка прежних ключей Postiz ещё не подтверждена. "
                                 "Разблокируйте связку ключей macOS и сохраните подключение с пустым полем ключа.")
        return public

    def public(self):
        with _LOCK:
            return self._public(self._record())

    def save(self, data):
        if not isinstance(data, dict):
            raise ValueError("Неверный формат подключения Postiz")
        with _LOCK:
            record = self._record()
            if "revision" in data and data["revision"] != self._public(record)["revision"]:
                raise ValueError("Подключение Postiz изменилось. Обновите настройки.")
            url = _base_url(data.get("base_url", record.get("base_url", "")))
            key = _validate_key(data.get("api_key", ""))
            previous = self._credential(record)
            if previous and url != record["base_url"] and not key:
                raise ValueError("Для нового адреса Postiz введите его ключ API")
            pending = self._pending(record)
            updated = {"base_url": url, "credential_id": previous, "pending_cleanup": pending}
            if key:
                reference = self._prefix(url) + uuid.uuid4().hex
                # Journal the prospective ref before writing the secret. Until activation commits,
                # the previous key remains active and this new ref is safe to collect on restart.
                staged = {**record, "pending_cleanup": [*pending, reference]}
                self.store.set_setting(_SETTINGS, staged)
                updated["credential_id"] = reference
                updated["pending_cleanup"] = [*pending, previous] if previous else pending
                try:
                    self.secrets.set(reference, key)
                    self.store.set_setting(_SETTINGS, updated)
                except Exception:
                    # Use the durable record to avoid ever deleting a committed active key.
                    # A failed cleanup retains its journal entry for the next explicit save.
                    try:
                        self._finish_cleanup(self._record())
                    except (sqlite3.Error, OSError):
                        pass
                    raise
            else:
                self.store.set_setting(_SETTINGS, updated)
            return self._finish_cleanup(updated)

    def remove_key(self):
        with _LOCK:
            record = self._record()
            previous = self._credential(record)
            pending = self._pending(record)
            if previous:
                pending.append(previous)
            revoked = {**record, "credential_id": None, "pending_cleanup": pending}
            self.store.set_setting(_SETTINGS, revoked)
            return self._finish_cleanup(revoked)

    def client(self, expected_revision=None):
        with _LOCK:
            record = self._record()
            binding = self._public(record)
            if expected_revision is not None and expected_revision != binding["revision"]:
                raise ValueError("Подключение Postiz изменилось. Повторно выберите канал.")
            if not binding["configured"]:
                raise ValueError("Укажите адрес и ключ Postiz в настройках")
            key = self.secrets.get(self._credential(record))
            if not key:
                raise ValueError("Ключ Postiz недоступен. Сохраните его заново.")
            return PostizClient(binding["base_url"], key)

    def integrations(self):
        return self.client().integrations()


_PLATFORMS = {"linkedin": ("linkedin", "linkedin-page"), "telegram": ("telegram",), "facebook": ("facebook",)}
_TIMEOUT = 15
_MAX_RESPONSE = 512 * 1024
_CONNECT_SLOTS = threading.BoundedSemaphore(8)
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_EXPLICIT_REJECTIONS = {400, 401, 403, 404, 405, 413, 415, 422, 429}


def matches_platform(identifier, platform):
    return isinstance(platform, str) and identifier in _PLATFORMS.get(platform, ())


def _valid_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Неоднозначный JSON")
    return result


def _connect_before(connection, deadline):
    # An OS resolver can block before a socket exists for request_deadline to close.
    # Only connect here. The thread never receives any HTTP headers or post content.
    if not _CONNECT_SLOTS.acquire(blocking=False):
        raise OSError("Слишком много незавершённых подключений")
    result = Future()
    abandoned = threading.Event()

    def connect():
        try:
            connection.connect()
        except Exception:
            result.set_exception(OSError("Соединение недоступно"))
        else:
            result.set_result(None)
        finally:
            if abandoned.is_set():
                connection.close()
            _CONNECT_SLOTS.release()

    try:
        threading.Thread(target=connect, daemon=True).start()
    except RuntimeError:
        _CONNECT_SLOTS.release()
        raise OSError("Соединение недоступно") from None
    try:
        result.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError:
        abandoned.set()
        raise


@dataclass(frozen=True)
class PostizClient:
    base_url: str
    _key: str = field(repr=False)

    def __post_init__(self):
        object.__setattr__(self, "base_url", _base_url(self.base_url))
        if not _validate_key(self._key):
            raise ValueError("Укажите ключ Postiz")

    def _request(self, method, endpoint, payload=None):
        url = urlsplit(self.base_url)
        path = url.path.rstrip("/") + endpoint
        # Resolve localhost to numeric loopback even if the machine's hosts file was changed.
        host = "127.0.0.1" if url.scheme == "http" and url.hostname == "localhost" else url.hostname
        if url.scheme == "https":
            connection = http.client.HTTPSConnection(host, url.port or 443, timeout=_TIMEOUT, context=tls_context())
        else:
            connection = http.client.HTTPConnection(host, url.port or 80, timeout=_TIMEOUT)
        headers = {"Accept": "application/json", "Authorization": self._key}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode()
        outcome = DeliveryRejected
        deadline = time.monotonic() + _TIMEOUT
        try:
            with request_deadline(connection, _TIMEOUT) as track:
                _connect_before(connection, deadline)
                if time.monotonic() >= deadline:
                    raise TimeoutError()
                if method == "POST":
                    outcome = DeliveryUnknown
                connection.request(method, path, body=body, headers=headers)
                with connection.getresponse() as response:
                    track(response)
                    if not 200 <= response.status < 300:
                        if response.status in _EXPLICIT_REJECTIONS:
                            raise DeliveryRejected(f"Postiz отклонил запрос (HTTP {response.status})")
                        raise outcome(f"Не удалось подтвердить запрос к Postiz (HTTP {response.status})")
                    length = response.length
                    if length is not None and length > _MAX_RESPONSE:
                        raise ValueError()
                    data = response.read(_MAX_RESPONSE + 1)
                    if len(data) > _MAX_RESPONSE or (length is not None and len(data) != length):
                        raise ValueError()
                    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (DeliveryUnknown, DeliveryRejected):
            raise
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise outcome("Не удалось получить корректный ответ Postiz") from None
        finally:
            connection.close()

    def integrations(self):
        rows = self._request("GET", "/integrations")
        if not isinstance(rows, list):
            raise DeliveryRejected("Postiz вернул неверный список каналов")
        result = []
        ids = set()
        for row in rows:
            if not isinstance(row, dict):
                raise DeliveryRejected("Postiz вернул неверный список каналов")
            account, provider, name = row.get("id"), row.get("identifier"), row.get("name")
            if (not _valid_id(account) or account in ids or not _valid_id(provider)
                    or not isinstance(name, str) or not name.strip() or len(name) > 512
                    or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in name)
                    or type(row.get("disabled")) is not bool):
                raise DeliveryRejected("Postiz вернул неполные или неоднозначные данные канала")
            ids.add(account)
            result.append({"id": account, "identifier": provider, "name": name, "disabled": row["disabled"]})
        return result

    def create_post(self, integration_id, platform, content, text_format='plain'):
        if not _valid_id(integration_id) or not isinstance(platform, str) or platform not in _PLATFORMS:
            raise DeliveryRejected("Выберите канал LinkedIn, Facebook или Telegram")
        if not isinstance(content, str) or not content.strip():
            raise DeliveryRejected("Для отправки нужен текст варианта")
        try:
            content.encode("utf-8")
        except UnicodeEncodeError:
            raise DeliveryRejected("Недопустимые символы в тексте варианта") from None
        channel = next((row for row in self.integrations() if row["id"] == integration_id), None)
        if not channel or channel["disabled"] or not matches_platform(channel["identifier"], platform):
            raise DeliveryRejected("Выбранный канал отключён, отсутствует или относится к другой площадке")
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        payload = {"type": "now", "date": stamp, "shortLink": False, "tags": [], "posts": [{
            "integration": {"id": integration_id}, "value": [{"content": content, "image": []}],
            "settings": {"__type": channel["identifier"]},
        }]}
        receipt = self._request("POST", "/posts", payload)
        if (not isinstance(receipt, list) or len(receipt) != 1 or not isinstance(receipt[0], dict)
                or not _valid_id(receipt[0].get("postId")) or receipt[0].get("integration") != integration_id):
            raise DeliveryUnknown("Postiz не подтвердил идентификаторы записи и выбранного канала")
        return {"post_id": receipt[0]["postId"], "integration_id": integration_id}

"""Download one bounded public MP4, then send it to a fixed, authenticated Google API."""
import http.client
import json
import re
from tempfile import TemporaryFile
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .delivery import DeliveryRejected, DeliveryUnknown
from .network import request_deadline
from .sources import PinnedHTTPS, validate_public_url
from .tls import tls_context

_MAX_VIDEO = 128 * 1024 * 1024
_HOST = 'www.googleapis.com'
_PATH = '/upload/youtube/v3/videos'


def _download(url, file):
    parts, ip = validate_public_url(url)
    conn = PinnedHTTPS(parts.hostname, ip, 443)
    try:
        path = urlunsplit(('', '', parts.path or '/', parts.query, ''))
        with request_deadline(conn, 90) as track:
            conn.request('GET', path, headers={'Accept': 'video/mp4, application/octet-stream', 'Accept-Encoding': 'identity'})
            with conn.getresponse() as response:
                track(response)
                mime = response.getheader('Content-Type', '').split(';', 1)[0].strip().lower()
                if (response.status != 200 or mime not in ('video/mp4', 'application/octet-stream')
                        or response.getheader('Content-Encoding', 'identity').lower() != 'identity'):
                    raise DeliveryRejected('Источник должен отдавать прямую ссылку на MP4 без перенаправления и сжатия')
                expected = response.length
                if expected is not None and not 0 < expected <= _MAX_VIDEO:
                    raise DeliveryRejected('Размер видео должен быть от 1 байта до 128 МиБ')
                total = 0
                while True:
                    chunk = response.read(min(256 * 1024, _MAX_VIDEO - total + 1))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_VIDEO:
                        raise DeliveryRejected('Видео превышает 128 МиБ')
                    file.write(chunk)
                if not total or expected is not None and total != expected:
                    raise DeliveryRejected('Видео получено не полностью')
                file.seek(0)
                if mime == 'application/octet-stream' and file.read(12)[4:8] != b'ftyp':
                    raise DeliveryRejected('Источник не подтвердил формат MP4')
                file.seek(0)
                return total
    finally:
        conn.close()


def _session_path(location):
    if (not isinstance(location, str) or len(location) > 8192 or not location.isascii()
            or any(ord(c) <= 32 or ord(c) == 127 or c in '\\#' for c in location)):
        raise ValueError()
    p = urlsplit(location)
    if p.scheme != 'https' or p.netloc != _HOST or p.path != _PATH:
        raise ValueError()
    pairs = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True, max_num_fields=10)
    fields = dict(pairs)
    if (len(fields) != len(pairs) or set(fields) - {'uploadType', 'upload_id', 'part'}
            or fields.get('uploadType', 'resumable') != 'resumable'
            or not re.fullmatch(r'[a-zA-Z0-9._~-]{1,4096}', fields.get('upload_id', ''))):
        raise ValueError()
    return p.path + '?' + p.query


def _google_request(token, method, path, headers, body, write_guard):
    from .native import _connect
    conn = http.client.HTTPSConnection(_HOST, timeout=20, context=tls_context())
    outcome = DeliveryRejected
    try:
        with request_deadline(conn, 120) as track:
            _connect(conn)
            with write_guard():
                if method == 'PUT':
                    outcome = DeliveryUnknown
                conn.request(method, path, body=body, headers={**headers, 'Authorization': 'Bearer ' + token})
                with conn.getresponse() as response:
                    track(response)
                    if method == 'POST' and response.status == 200:
                        return _session_path(response.getheader('Location'))
                    if method == 'PUT' and response.status in (200, 201):
                        expected = response.length
                        raw = response.read(512 * 1024 + 1)
                        if len(raw) > 512 * 1024 or expected is not None and len(raw) != expected:
                            raise ValueError()
                        return json.loads(raw)
                    if response.status in (400, 401, 403, 404, 405, 413, 415, 422, 429):
                        raise DeliveryRejected('YouTube отклонил загрузку (HTTP ' + str(response.status) + ')')
                    raise outcome('YouTube не подтвердил загрузку (HTTP ' + str(response.status) + ')')
    except (DeliveryUnknown, DeliveryRejected):
        raise
    except Exception:
        raise outcome('Не получено подтверждение YouTube. Проверьте канал перед повторной загрузкой.') from None
    finally:
        conn.close()


def upload_youtube(account, url, metadata, write_guard):
    try:
        with TemporaryFile() as file:
            size = _download(url, file)
            body = json.dumps(metadata, ensure_ascii=False).encode('utf-8')
            path = _google_request(account['token'], 'POST', _PATH + '?uploadType=resumable&part=snippet%2Cstatus',
                                   {'Content-Type': 'application/json; charset=UTF-8', 'Content-Length': str(len(body)),
                                    'X-Upload-Content-Length': str(size), 'X-Upload-Content-Type': 'video/mp4'},
                                   body, write_guard)
            result = _google_request(account['token'], 'PUT', path,
                                     {'Content-Type': 'video/mp4', 'Content-Length': str(size)}, file, write_guard)
    except (DeliveryRejected, DeliveryUnknown):
        raise
    except Exception:
        raise DeliveryRejected('Не удалось получить видео с публичного HTTPS-источника') from None
    if not isinstance(result, dict):
        raise DeliveryUnknown('YouTube не вернул сведения о видео')
    video_id, snippet, status = result.get('id'), result.get('snippet'), result.get('status')
    if (not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id)
            or not isinstance(snippet, dict) or snippet.get('channelId') != account['target']
            or not isinstance(status, dict) or status.get('privacyStatus') != metadata['status']['privacyStatus']
            or status.get('uploadStatus') not in ('uploaded', 'processed')):
        raise DeliveryUnknown('YouTube не подтвердил видео, канал или видимость. Проверьте YouTube Studio.')
    return video_id

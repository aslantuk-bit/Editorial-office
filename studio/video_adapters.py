"""Owned YouTube uploads and TikTok inbox handoffs through the providers' APIs."""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .delivery import DeliveryRejected, DeliveryUnknown, DeliveryNotPublished
from .sources import public_url_shape
from .video_upload import upload_youtube


def _tiktok_data(response, ambiguous=DeliveryRejected):
    error = response.get('error') if isinstance(response, dict) else None
    code = error.get('code') if isinstance(error, dict) else None
    if not isinstance(code, str) or not code:
        raise ambiguous('TikTok не подтвердил результат запроса')
    if code != 'ok':
        if code == 'url_ownership_unverified':
            raise DeliveryRejected('Подтвердите домен или префикс URL видео в TikTok for Developers')
        raise DeliveryRejected('TikTok отклонил запрос. Проверьте токен и разрешения аккаунта.')
    if not isinstance(response.get('data'), dict):
        raise ambiguous('TikTok не вернул данные операции')
    return response['data']


def verify(account, call):
    target = account['target']
    if account['platform'] == 'youtube':
        result = call('channels?part=snippet&mine=true')
        items = result.get('items') if isinstance(result, dict) else None
        # videos.insert uploads to the authenticated channel and takes no channel selector.
        if (not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict)
                or items[0].get('id') != target or result.get('nextPageToken')):
            raise DeliveryRejected('Токен должен принадлежать выбранному каналу YouTube')
        name = items[0].get('snippet', {}).get('title')
    elif account['platform'] == 'tiktok':
        data = _tiktok_data(call('user/info/?fields=open_id,display_name'))
        profile = data.get('user')
        if not isinstance(profile, dict) or profile.get('open_id') != target:
            raise DeliveryRejected('TikTok не подтвердил выбранный open_id')
        name = profile.get('display_name')
    else:
        raise DeliveryRejected('Неизвестная видеоплощадка')
    return {'target': target, 'remote_name': str(name or target)[:250]}


def _video_url(media):
    url = media.get('url') if isinstance(media, dict) else None
    if (not isinstance(url, str) or media.get('kind') != 'video' or len(url) > 2000
            or any(ord(c) <= 32 or c.isspace() or c in '\\#' for c in url)
            or not public_url_shape(url)):
        raise DeliveryRejected('Укажите прямую публичную HTTPS-ссылку на видео MP4')
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.port not in (None, 443) or parts.username is not None:
        raise DeliveryRejected('Укажите прямую публичную HTTPS-ссылку без учётных данных')
    return url


def _valid_publish_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._~-]{1,64}', value) is not None


def _pending(account, remote_id, start, now):
    return {'pending': True, 'remote_id': remote_id, 'target': account['target'], 'platform': 'tiktok',
            'started_at': start.isoformat(), 'next_check_at': (now + timedelta(seconds=10)).isoformat()}


def _check_inbox(account, call, pending):
    if (not isinstance(pending, dict) or pending.get('pending') is not True
            or pending.get('target') != account['target'] or pending.get('platform') != 'tiktok'
            or not _valid_publish_id(pending.get('remote_id'))):
        raise DeliveryUnknown('Квитанция TikTok не соответствует выбранному аккаунту')
    now = datetime.now(timezone.utc)
    try:
        start = datetime.fromisoformat(pending['started_at'])
        if start.tzinfo is None or start > now:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise DeliveryUnknown('Недействительная дата квитанции TikTok') from None
    remote_id = pending['remote_id']
    try:
        result = call('post/publish/status/fetch/', {'publish_id': remote_id})
        status = _tiktok_data(result).get('status')
    except (DeliveryUnknown, DeliveryRejected, OSError):
        # A failed read cannot invalidate an accepted init. Only poll the existing ID.
        status = 'PROCESSING_DOWNLOAD'
    if status in ('SEND_TO_USER_INBOX', 'PUBLISH_COMPLETE'):
        return {'handoff': True, 'post_id': remote_id}
    if status == 'FAILED':
        raise DeliveryNotPublished('TikTok сообщил о неудачной обработке видео')
    if status != 'PROCESSING_DOWNLOAD':
        raise DeliveryUnknown('TikTok вернул неизвестный статус. Проверьте входящие в приложении.')
    now = datetime.now(timezone.utc)
    if now - start >= timedelta(minutes=5):
        raise DeliveryUnknown('За пять минут TikTok не подтвердил доставку. Проверьте входящие в приложении.')
    return _pending(account, remote_id, start, now)


def publish(account, content, media, call, write_guard, pending=None):
    platform = account['platform']
    if pending is not None:
        if platform != 'tiktok':
            raise DeliveryUnknown('Квитанция относится к другой видеоплощадке')
        return _check_inbox(account, call, pending)
    url = _video_url(media)
    if platform == 'youtube':
        title = media.get('title')
        if (not isinstance(title, str) or not title.strip() or len(title) > 100
                or any(c in title for c in '<>')):
            raise DeliveryRejected('Для YouTube нужен заголовок до 100 символов без угловых скобок')
        try:
            title.encode('utf-8')
            if not isinstance(content, str) or len(content.encode('utf-8')) > 5000 or any(c in content for c in '<>'):
                raise ValueError()
        except ValueError:
            raise DeliveryRejected('Проверьте заголовок и описание YouTube. Описание — до 5000 байт UTF-8 без угловых скобок.') from None
        if media.get('privacy') not in ('private', 'unlisted', 'public') or type(media.get('made_for_kids')) is not bool:
            raise DeliveryRejected('Укажите видимость YouTube и предназначено ли видео для детей')
        metadata = {'snippet': {'title': title, 'description': content},
                    'status': {'privacyStatus': media['privacy'], 'selfDeclaredMadeForKids': media['made_for_kids']}}
        if 'is_ai_generated' in media:
            if type(media['is_ai_generated']) is not bool:
                raise DeliveryRejected('Укажите, содержит ли видео изменённые или синтетические материалы')
            metadata['status']['containsSyntheticMedia'] = media['is_ai_generated']
        return upload_youtube(account, url, metadata, write_guard)
    if platform != 'tiktok':
        raise DeliveryRejected('Неизвестная видеоплощадка')
    # The bound write call holds the same account revision guard as all other native writes.
    payload = {'source_info': {'source': 'PULL_FROM_URL', 'video_url': url}}
    result = call('post/publish/inbox/video/init/', payload, write=True)
    remote_id = _tiktok_data(result, DeliveryUnknown).get('publish_id')
    if not _valid_publish_id(remote_id):
        raise DeliveryUnknown('TikTok не подтвердил идентификатор передачи. Проверьте входящие в приложении.')
    now = datetime.now(timezone.utc)
    return _pending(account, remote_id, now, now)

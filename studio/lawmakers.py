"""Законопроекты: Курултай (quryltai.kz, открытый API сайта) и портал «Открытые НПА» (legalacts.egov.kz).

Сайт Курултая собран на Angular и без JavaScript пуст, поэтому список и карточки берутся из его API
(тот же, что вызывает сама страница). Портал «Открытые НПА» отдаёт русский текст только после выбора языка:
для этого достаточно cookie egovLang=ru. Архивные версии проектов портал не показывает (404),
поэтому они в темы не попадают.
"""
import html
import io
import json
import re
import zipfile
from datetime import datetime, time, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

from .sources import extract_html, fetch_public

ALMATY = ZoneInfo('Asia/Almaty')
PARLIAMENT = ('quryltai.kz', 'mazhilis.parlam.kz')
LEGALACTS = 'legalacts.egov.kz'
LEGALACTS_DAYS = 14
TYPES = {'629': 'Проект закона', '7002': 'Концепция проекта закона'}
PLACEHOLDER = re.compile(r'^\s*законопроект\s*\d*\s*$', re.I)


def _host(url):
    return (urlsplit(url).hostname or '').lower()


def _json(url, lang='ru'):
    response = fetch_public(url, headers={'Accept-Language': lang, 'Accept': 'application/json'})
    try:
        return json.loads(response['text'])
    except (ValueError, KeyError):
        raise ValueError('Источник вернул не JSON') from None


def _iso(epoch):
    try:
        return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _clean(text):
    return re.sub(r'\s+', ' ', html.unescape(str(text or ''))).strip()


# ---------- Курултай ----------

def _parliament_listing(url):
    host = _host(url)
    path = urlsplit(url).path
    data = _json(url)
    found = []
    for row in data.get('result') or []:
        title = _clean(row.get('title'))
        if not title or PLACEHOLDER.match(title) or not row.get('id'):
            continue
        if '/draft-laws/' in path:
            found.append({'url': f'https://{host}/ru/all-bill/{row["id"]}', 'title': 'Законопроект в Курултае: «' + title + '»',
                          'published_at': _iso(row.get('publish_date') or row.get('timestamp')), 'feed': url})
        elif '/posts/' in path:
            found.append({'url': f'https://{host}/ru/multimedia-center/news/{row["id"]}', 'title': title,
                          'published_at': _iso(row.get('timestamp')), 'feed': url})
    return found


def docx_text(raw):
    """Текст документа Word без сторонних библиотек: абзацы word/document.xml."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            xml = z.read('word/document.xml').decode('utf-8', errors='replace')
    except (zipfile.BadZipFile, KeyError, OSError):
        return ''
    paragraphs = []
    for p in re.findall(r'<w:p[ >].*?</w:p>', xml, re.S):
        text = ''.join(re.findall(r'<w:t[^>]*>([^<]*)</w:t>', p))
        if text.strip():
            paragraphs.append(html.unescape(text))
    return '\n'.join(paragraphs)


def _parliament_page(url):
    host = _host(url)
    m = re.match(r'^/(?:ru|kk|en)/(all-bill|multimedia-center/news)/(\d+)/?$', urlsplit(url).path)
    if not m:
        return None
    kind, ident = m.groups()
    if kind == 'all-bill':
        d = _json(f'https://{host}/api/core/draft-laws/{ident}/')
        parts = ['Законопроект в Курултае Республики Казахстан: «' + _clean(d.get('title')) + '»']
        committee = (d.get('main_committee') or {}).get('name')
        if committee:
            parts.append('Головной комитет: ' + _clean(committee))
        if d.get('publish_date'):
            parts.append('Дата на сайте Курултая: ' + datetime.fromtimestamp(int(d['publish_date']), ALMATY).strftime('%d.%m.%Y'))
        docs = d.get('documents') or []
        if docs:
            parts.append('Документы: ' + '; '.join(_clean(x.get('filename')) + (x.get('extension') or '') for x in docs))
        if any(d.get(k) for k in ('number_for', 'number_against', 'number_abstained')):
            parts.append(f'Голосование: за {d.get("number_for")}, против {d.get("number_against")}, воздержались {d.get("number_abstained")}')
        # Текст самого проекта (и принятого закона, если он уже есть): без него разбор нормы невозможен.
        for doc in sorted(docs, key=lambda x: 'принят' not in str(x.get('filename', '')).lower())[:2]:
            if (doc.get('extension') or '').lower() != '.docx' or not doc.get('document_url'):
                continue
            try:
                raw = fetch_public(doc['document_url']).get('raw') or b''
            except ValueError:
                continue
            text = docx_text(raw)
            if text:
                parts.append('\n' + _clean(doc.get('filename')).upper() + ':\n' + text)
        return {'url': url, 'title': _clean(d.get('title')), 'text': '\n'.join(parts), 'published_at': _iso(d.get('publish_date'))}
    d = _json(f'https://{host}/api/main/posts/{ident}/')
    body = extract_html(d.get('description') or '')['text'] if d.get('description') else _clean(d.get('short_description'))
    return {'url': url, 'title': _clean(d.get('title')), 'text': _clean(d.get('title')) + '\n\n' + body, 'published_at': _iso(d.get('timestamp'))}


# ---------- Открытые НПА ----------

def _legalacts_get(url):
    # Язык портала задаёт одна cookie; без неё карточки и список идут на казахском.
    return fetch_public(url, headers={'Cookie': 'egovLang=ru'})


def _legalacts_listing(url, at):
    kind = (parse_qs(urlsplit(url).query).get('typeId') or ['629'])[0]
    since = (at.astimezone(ALMATY) - timedelta(days=LEGALACTS_DAYS)).strftime('%d.%m.%Y')
    query = {'searchValue': '', 'categoryId': '', 'governmentId': '', 'typeId': kind, 'status': '', 'searchType': 'PART', 'toXls': '0',
             'pastBeginDate': '', 'pastEndDate': '', 'createBeginDate': since, 'createEndDate': ''}
    page = _legalacts_get(f'https://{LEGALACTS}/application/advancedsearch?' + urlencode(query))['text']
    label = TYPES.get(kind, 'Проект НПА')
    found = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        cells = [_clean(re.sub(r'<[^>]+>', ' ', c)) for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        ident = re.search(r'/npa/view\?id=(\d+)', row)
        if not ident or len(cells) < 6 or cells[3] == 'Архив':
            continue
        title, author, created = cells[1], cells[2], cells[5]
        try:
            day = datetime.strptime(created, '%d/%m/%Y').date()
        except ValueError:
            continue
        # У портала только дата: конец того дня по Алматы, но не позже момента обхода.
        published = min(datetime.combine(day, time(23, 59), ALMATY), at.astimezone(ALMATY))
        found.append({'url': f'https://{LEGALACTS}/npa/view?id={ident.group(1)}', 'title': f'{label} на публичном обсуждении: {title} ({author})',
                      'published_at': published.isoformat(), 'feed': url})
    return found


def _legalacts_page(url):
    if not re.match(r'^/npa/view$', urlsplit(url).path):
        return None
    response = _legalacts_get(url)
    parsed = extract_html(response['text'])
    text = parsed['text']
    start = text.find('Статус:')
    head = text.rfind('Скачать (docx)', 0, start) if start > 0 else -1
    if head > 0:
        text = text[head + len('Скачать (docx)'):]  # меню и фильтры портала до карточки проекта не нужны
    for tail in ('Комментарии', 'Оставить комментарий'):
        cut = text.find(tail, 2000)
        if cut > 0:
            text = text[:cut]
    text = text.strip()
    title = text.split('\n', 1)[0].strip() if text else parsed['title']
    return {'url': url, 'title': title[:300], 'text': text, 'published_at': None}


# ---------- точки входа ----------

def read_listing(url, at):
    host = _host(url)
    if host in PARLIAMENT:
        return _parliament_listing(url)
    if host == LEGALACTS:
        return _legalacts_listing(url, at)
    raise ValueError('Для этого адреса нет чтения через API')


def read_page(url):
    """Страница, которую обычным чтением не взять. None: читать как обычную страницу."""
    host = _host(url)
    if host in PARLIAMENT:
        return _parliament_page(url)
    if host == LEGALACTS:
        return _legalacts_page(url)
    return None

import io
import json
import unittest
import zipfile
from datetime import datetime, timezone
from unittest.mock import patch

from studio import lawmakers
from studio.morning import is_law_topic
from studio.source_catalog import CATALOG, RETIRED

AT = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def docx(*paragraphs):
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('word/document.xml', f'<w:document><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def fake(routes):
    calls = []

    def fetch(url, redirects=0, headers=None):
        calls.append((url, headers))
        for key, value in routes.items():
            if key in url:
                return value
        raise ValueError('нет маршрута ' + url)
    fetch.calls = calls
    return fetch


class ParliamentTests(unittest.TestCase):
    def test_draft_laws_listing_in_russian_skips_placeholders(self):
        data = {'result': [{'id': 84, 'title': 'О внесении изменений в Трудовой кодекс', 'publish_date': 1796601600},
                           {'id': 82, 'title': 'Законопроект 2', 'publish_date': 1796601600}]}
        f = fake({'/api/core/draft-laws/': {'text': json.dumps(data, ensure_ascii=False)}})
        with patch.object(lawmakers, 'fetch_public', f):
            found = lawmakers.read_listing('https://quryltai.kz/api/core/draft-laws/?limit=20', AT)
        self.assertEqual([x['url'] for x in found], ['https://quryltai.kz/ru/all-bill/84'])
        self.assertTrue(found[0]['title'].startswith('Законопроект в Курултае: «О внесении'))
        self.assertTrue(found[0]['published_at'].startswith('2026-12-'))
        self.assertEqual(f.calls[0][1]['Accept-Language'], 'ru')
        self.assertTrue(is_law_topic(found[0]))

    def test_bill_page_reads_card_and_docx_text(self):
        card = {'id': 84, 'title': 'О труде', 'publish_date': 1796601600, 'main_committee': {'name': 'Комитет по социально-культурному развитию'},
                'documents': [{'filename': 'Проект закона', 'extension': '.docx', 'document_url': 'https://quryltai.kz/media/84/p.docx'}]}
        f = fake({'/api/core/draft-laws/84/': {'text': json.dumps(card, ensure_ascii=False)},
                  '/media/84/p.docx': {'raw': docx('Статья 1. Внести изменения', 'в Трудовой кодекс')}})
        with patch.object(lawmakers, 'fetch_public', f):
            page = lawmakers.read_page('https://quryltai.kz/ru/all-bill/84')
        self.assertIn('Головной комитет: Комитет по социально-культурному развитию', page['text'])
        self.assertIn('ПРОЕКТ ЗАКОНА:\nСтатья 1. Внести изменения\nв Трудовой кодекс', page['text'])

    def test_news_page_and_unknown_hosts(self):
        post = {'id': 262, 'title': 'Курултай одобрил в первом чтении', 'timestamp': '1796829240', 'description': '<p>9 декабря, Астана.</p>'}
        f = fake({'/api/main/posts/262/': {'text': json.dumps(post, ensure_ascii=False)}})
        with patch.object(lawmakers, 'fetch_public', f):
            page = lawmakers.read_page('https://quryltai.kz/ru/multimedia-center/news/262')
        self.assertIn('9 декабря, Астана.', page['text'])
        self.assertIsNone(lawmakers.read_page('https://example.org/news/1'))
        self.assertIsNone(lawmakers.read_page('https://quryltai.kz/ru/home'))


class LegalactsTests(unittest.TestCase):
    ROWS = '''<table><tr><th>№</th></tr>
    <tr><td>1</td><td>О ратификации Конвенции</td><td>АФМ РК</td><td></td><td>Проект Закона</td><td>09/12/2026</td><td>30/12/2026</td><td><a href="/npa/view?id=15960614">Подробнее</a></td></tr>
    <tr><td>2</td><td>Старая версия</td><td>МКИ РК</td><td>Архив</td><td>Проект Закона</td><td>08/12/2026</td><td>30/12/2026</td><td><a href="/npa/view?id=15933615">Подробнее</a></td></tr>
    <tr><td>3</td><td>Сегодняшний проект</td><td>МВД РК</td><td></td><td>Проект Закона</td><td>10/12/2026</td><td>06/01/2027</td><td><a href="/npa/view?id=15961474">Подробнее</a></td></tr></table>'''

    def test_listing_in_russian_without_archive_and_no_future_dates(self):
        f = fake({'/application/advancedsearch': {'text': self.ROWS}})
        with patch.object(lawmakers, 'fetch_public', f):
            found = lawmakers.read_listing('https://legalacts.egov.kz/application/advancedsearch?typeId=629', AT)
        self.assertEqual([x['url'][-8:] for x in found], ['15960614', '15961474'])
        self.assertIn('createBeginDate=26.11.2026', f.calls[0][0])
        self.assertEqual(f.calls[0][1], {'Cookie': 'egovLang=ru'})
        self.assertLessEqual(datetime.fromisoformat(found[1]['published_at']), AT)
        self.assertTrue(all(is_law_topic(x) for x in found))

    def test_project_page_drops_portal_menu(self):
        page_html = '<html><title>Открытые НПА</title><body><div>Указ</div><div>Скачать (docx)</div><h1>Закон «О НПО»</h1><p>Статус:</p><p>Обсуждение завершено</p><p>Краткое содержание: текст</p></body></html>'
        f = fake({'/npa/view': {'text': page_html, 'content_type': 'text/html'}})
        with patch.object(lawmakers, 'fetch_public', f):
            page = lawmakers.read_page('https://legalacts.egov.kz/npa/view?id=1')
        self.assertEqual(page['title'], 'Закон «О НПО»')
        self.assertNotIn('Указ', page['text'])


class CatalogTests(unittest.TestCase):
    def test_parliament_archive_retired_and_new_sources_in_catalog(self):
        urls = {c['url']: c for c in CATALOG}
        self.assertNotIn('https://www.parlam.kz/ru/mazhilis/news', urls)
        self.assertIn('https://www.parlam.kz/ru/mazhilis/news', RETIRED[3])
        self.assertEqual(urls['https://quryltai.kz/api/core/draft-laws/?limit=20']['kind'], 'api')
        self.assertEqual(urls['https://legalacts.egov.kz/application/advancedsearch?typeId=7002']['kind'], 'api')


if __name__ == '__main__':
    unittest.main()

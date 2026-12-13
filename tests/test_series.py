import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.store import Store
from studio.series import import_series, files_dir, series_file
from tests.test_morning import Fake, bank, SOURCE_TEXT

JPEG = b'\xff\xd8\xff\xe0series-cover'
PDF = b'%PDF-1.4 preview'


def spec():
    return {'slug': 'nk-test', 'title': 'Серия: проверка', 'note': 'Три поста', 'langs': ['ru', 'kk'],
            'posts': [{'order': 0, 'when': 'Превью', 'title': 'Превью', 'body': 'Текст превью', 'cover': '00.jpg', 'attachment': 'preview.pdf'},
                      {'order': 2, 'when': 'Пн 13:00', 'title': 'Второй', 'body': 'Текст два', 'cover': '02.jpg'},
                      {'order': 1, 'when': 'Пн 08:00', 'title': 'Первый', 'body': 'Текст один', 'cover': '01.jpg'}]}


class SeriesTests(unittest.TestCase):
    def setUp(self):
        from studio.server import Application
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.src = root / 'src';self.src.mkdir()
        for name in ('00.jpg', '01.jpg', '02.jpg'):
            (self.src / name).write_bytes(JPEG + name.encode())
        (self.src / 'preview.pdf').write_bytes(PDF)
        self.store = Store(root / 'data' / 'db');self.store.set_setting('candidate_bank', bank())
        self.app = Application(self.store)
        self.app.model_pair = lambda *a, **k: (Fake(), Fake())
        self.app.search_model = lambda *a, **k: Fake()
        self.app.research.run = lambda *a, **k: {'candidates': [], 'persisted': True}
        self.patch = patch('studio.morning.read_source', lambda url, prefer_article=False: {'id': url, 'url': url, 'title': 't', 'text': SOURCE_TEXT})
        self.patch.start()

    def tearDown(self):
        self.patch.stop();self.app.executor.shutdown(wait=True);self.app.pick_executor.shutdown(wait=True)
        self.app.investigate_executor.shutdown(wait=True);self.tmp.cleanup()

    def test_series_is_a_separate_block_in_order_and_not_in_the_morning_list(self):
        import_series(self.store, spec(), self.src)
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        view = self.app.dispatch('GET', '/api/picks', {})[1]
        self.assertEqual(len(view['waiting']), 3)
        self.assertFalse(any(m['pick'].get('series') for m in view['waiting'] + view['chosen']))
        [block] = view['series']
        self.assertEqual((block['slug'], block['title']), ('nk-test', 'Серия: проверка'))
        self.assertEqual([m['title'] for m in block['posts']], ['Превью', 'Первый', 'Второй'])
        self.assertEqual({m['cover_style'] for m in block['posts']}, {'series'})
        self.assertEqual(block['posts'][0]['pick']['langs'], ['ru', 'kk'])

    def test_import_twice_creates_nothing_new(self):
        first = import_series(self.store, spec(), self.src)
        second = import_series(self.store, spec(), self.src)
        self.assertEqual(len(first['created']), 3)
        self.assertEqual((second['created'], sorted(second['kept'])), ([], sorted(first['created'])))
        self.assertEqual(sum(1 for m in self.store.list() if m.get('pick', {}).get('series')), 3)

    def test_cover_and_attachment_come_from_series_files(self):
        ids = import_series(self.store, spec(), self.src)['created']
        status, cover = self.app.dispatch('GET', '/api/picks/' + ids[0] + '/cover', {})
        self.assertEqual((status, cover['style']), (200, 'series'))
        self.assertEqual(base64.b64decode(cover['image'].split(',', 1)[1]), JPEG + b'00.jpg')
        status, pdf = self.app.dispatch('GET', '/api/picks/' + ids[0] + '/attachment', {})
        self.assertEqual((status, pdf['name']), (200, 'preview.pdf'))
        self.assertEqual(base64.b64decode(pdf['data'].split(',', 1)[1]), PDF)
        self.assertEqual(self.app.dispatch('GET', '/api/picks/' + ids[1] + '/attachment', {})[0], 404)

    def test_series_cover_cannot_be_swapped_and_files_stay_inside_series_folder(self):
        ids = import_series(self.store, spec(), self.src)['created']
        m = self.store.get(ids[1])
        self.assertEqual(self.app.dispatch('POST', '/api/picks/' + m['id'] + '/cover', {'revision': m['revision']})[0], 422)
        self.assertTrue(files_dir(self.store).joinpath('nk-test', '01.jpg').is_file())
        for bad in ('../db', '/etc/hosts', 'nk-test/../../db', ''):
            with self.assertRaises(KeyError):
                series_file(self.store, bad)
        with self.assertRaises(ValueError):
            import_series(self.store, {**spec(), 'slug': '../x'}, self.src)

    def test_translate_fills_kazakh_and_english(self):
        ids = import_series(self.store, spec(), self.src)['created']
        status, _ = self.app.dispatch('POST', '/api/picks/' + ids[1] + '/translate', {})
        self.app.pick_executor.submit(lambda: None).result()
        m = self.store.get(ids[1])
        self.assertEqual((status, m['kk_body'], m['en_body'], m['pick']['kk_title']), (202, 'Пост kk', 'Post en', 'Тақырып'))
        self.assertEqual(m['body'], 'Текст два')

    def test_series_does_not_steal_morning_manners_and_covers(self):
        from studio.morning import MorningPicks
        import_series(self.store, spec(), self.src)
        manners, covers = MorningPicks(self.store, Fake(), Fake(), Fake()).recent_styles()
        self.assertEqual((manners, covers), ([], []))

    def test_delivery_uses_series_cover(self):
        ids = import_series(self.store, spec(), self.src)['created']
        sent = {}
        class Client:
            accounts = [{'platform': 'facebook', 'verified': True, 'target': '1', 'token': 't'}]
            def create_post(s, aid, platform, content, media=None, pending=None, text_format='plain', footer=None):
                sent[platform] = media;return {'post_id': '7'}
        accounts = [{'id': 'telegram', 'platform': 'telegram', 'name': 'tg', 'verified': True, 'key_present': True}]
        self.app.accounts.public = lambda: {'accounts': accounts}
        self.app.accounts.client = lambda: Client()
        hosted = []
        def host(page, token, jpeg, **k):
            hosted.append(jpeg);return 'https://cdn.example/c.jpg'
        m = self.store.get(ids[2])
        with patch('studio.cover.host_on_facebook_page', host), patch('studio.cover.render_cover', side_effect=AssertionError('не рисовать')):
            self.app.dispatch('POST', '/api/picks/' + m['id'] + '/publish', {'revision': m['revision']})
            self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual(hosted, [JPEG + b'01.jpg'])
        self.assertEqual(sent['telegram']['url'], 'https://cdn.example/c.jpg')


if __name__ == '__main__':
    unittest.main()

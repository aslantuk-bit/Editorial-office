import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.morning import AI_NOTE
from studio.store import Store


class PersonalTests(unittest.TestCase):
    def setUp(self):
        from studio.server import Application
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data' / 'db')
        self.app = Application(self.store)
        def no_model(*a, **k):
            raise ValueError('Модель для перевода не выбрана')
        self.app.model_pair = no_model   # тестам без перевода модель не нужна; тесты перевода её подставляют

    def tearDown(self):
        self.app.executor.shutdown(wait=True);self.app.pick_executor.shutdown(wait=True)
        self.app.investigate_executor.shutdown(wait=True);self.tmp.cleanup()

    def call(self, method, path, data=None):
        return self.app.dispatch(method, path, data or {})

    def series(self, slug='nk-test', tool=None):
        from studio.series import import_series
        src = Path(self.tmp.name) / ('src-' + slug);src.mkdir()
        (src / '00.jpg').write_bytes(b'\xff\xd8cover0');(src / '01.jpg').write_bytes(b'\xff\xd8cover1');(src / 'p.pdf').write_bytes(b'%PDF-1.4')
        spec = {'slug': slug, 'title': 'Серия НК', 'note': 'Два поста', 'langs': ['ru', 'kk'],
                'posts': [{'order': 1, 'when': 'Пн 08:00', 'title': 'Первый', 'body': 'Текст один', 'cover': '01.jpg'},
                          {'order': 0, 'when': 'Превью', 'title': 'Превью', 'body': 'Текст превью', 'cover': '00.jpg', 'attachment': 'p.pdf'}]}
        import_series(self.store, spec, src)
        first = [m for m in self.store.list() if m['pick']['series']['order'] == 1][0]
        self.store.update_pick(first['id'], first['revision'], {'kk_body': 'Бір мәтін', 'pick': {**first['pick'], 'kk_title': 'Бірінші'}})
        if tool:
            from studio.series import files_dir
            (files_dir(self.store) / slug / 'series.json').write_text(json.dumps({'cover_tool': str(tool)}))
        return self.app.personal.import_series(slug)

    def test_own_post_draft_edit_publish_with_link(self):
        code, post = self.call('POST', '/api/personal', {'title': '', 'body': '  Личная мысль  '})
        self.assertEqual((code, post['body'], post['status'], post['ai_note']), (200, 'Личная мысль', 'draft', False))
        code, post = self.call('POST', f"/api/personal/{post['id']}/edit", {'revision': 1, 'fields': {'title': 'Мысль 🔥', 'body': '👉 **Поправленная** мысль'}})
        self.assertEqual((code, post['title'], post['body']), (200, 'Мысль 🔥', '👉 **Поправленная** мысль'))
        self.assertIn('не выбрана', post['translation_error'])
        [view] = self.call('GET', '/api/personal')[1]['drafts']
        self.assertEqual(view['text'], 'Мысль 🔥\n\n👉 Поправленная мысль')   # свой пост: без строки об ИИ
        url = 'https://www.facebook.com/someone/posts/123'
        code, post = self.call('POST', f"/api/personal/{post['id']}/published", {'revision': post['revision'], 'url': url})
        self.assertEqual((code, post['status'], post['url']), (200, 'published', url))
        code, view = self.call('GET', '/api/personal')
        self.assertEqual((len(view['drafts']), len(view['published'])), (0, 1))

    def test_editor_markup_goes_out_as_plain_text_and_empty_kk_resets_languages(self):
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        _, post = self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': 1, 'fields': {'body': '📌 **Важно:** текст\n\n- пункт', 'kk_body': ''}})
        self.assertEqual((post['langs'], post['kk_body']), (['ru'], ''))
        view = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        self.assertNotIn('**', view['text']);self.assertIn('📌 Важно: текст', view['text'])
        sent = {};self.connect_platforms(sent);self.deliver(one['id'], ['telegram'])
        self.assertNotIn('**', sent['telegram'][0]);self.assertIn('📌 Важно: текст', sent['telegram'][0])
        self.assertEqual(self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': 2, 'fields': {'url': 'x'}})[0], 422)

    def translate_with(self, model):
        self.app.model_pair = lambda *a, **k: (model, model)

    def test_ru_edit_refreshes_kazakh_translation_but_kk_edit_is_kept(self):
        from tests.test_morning import Fake
        self.translate_with(Fake())
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        _, post = self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': 1, 'fields': {'title': 'Первый', 'body': 'Новый текст', 'kk_title': 'Бірінші', 'kk_body': 'Бір мәтін'}})
        self.assertTrue(post['translation_started'])
        self.assertTrue(self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]['translating'] in (True, False))
        self.app.pick_executor.submit(lambda: None).result()
        post = self.app.personal.get(one['id'])
        self.assertEqual((post['kk_title'], post['kk_body'], post['translation']['status']), ('Тақырып', 'Пост kk', 'done'))
        # правка на обеих вкладках: казахский автора не перезаписывается
        _, post = self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': post['revision'], 'fields': {'title': 'Первый', 'body': 'Ещё текст', 'kk_title': 'Менің', 'kk_body': 'Менің мәтінім'}})
        self.assertNotIn('translation_started', post)
        self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual(self.app.personal.get(one['id'])['kk_body'], 'Менің мәтінім')
        # только казахская правка: перевода нет
        _, post = self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': post['revision'], 'fields': {'kk_body': 'Тағы'}})
        self.assertNotIn('translation_started', post)

    def test_manual_translate_for_own_post_and_failure_is_visible(self):
        from tests.test_morning import Fake
        _, post = self.call('POST', '/api/personal', {'body': 'Мой текст'})
        self.translate_with(Fake())
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/translate")[0], 202)
        self.app.pick_executor.submit(lambda: None).result()
        post = self.app.personal.get(post['id'])
        self.assertEqual((post['kk_title'], post['kk_body'], post['langs']), ('', 'Пост kk', ['ru', 'kk']))   # без заголовка — без казахского заголовка
        # модель не ответила и после повторов: переводчик «Подборки» возвращает пустой перевод
        empty = {'kk_title': '', 'kk_body': '', 'en_title': '', 'en_body': ''}
        with patch('studio.morning.MorningPicks.translate', return_value=empty):
            self.call('POST', f"/api/personal/{post['id']}/translate");self.app.pick_executor.submit(lambda: None).result()
        view = self.call('GET', '/api/personal')[1]['drafts'][0]
        self.assertEqual((view['translation']['status'], view['kk_body'], view['translating']), ('failed', 'Пост kk', False))

    def test_edit_saves_even_when_no_model_for_translation(self):
        def none(*a, **k):
            raise ValueError('Выберите модель подготовки в «Настройках»')
        self.app.model_pair = none
        _, post = self.call('POST', '/api/personal', {'body': 'Текст'})
        code, post = self.call('POST', f"/api/personal/{post['id']}/edit", {'revision': 1, 'fields': {'body': 'Другой'}})
        self.assertEqual((code, post['body']), (200, 'Другой'));self.assertIn('Настройках', post['translation_error'])
        self.assertEqual(self.app.personal.get(post['id'])['translation']['status'], 'failed')

    def test_published_without_link_then_link_added_and_back_to_draft(self):
        _, post = self.call('POST', '/api/personal', {'body': 'Текст'})
        _, post = self.call('POST', f"/api/personal/{post['id']}/published", {'revision': 1, 'url': ''})
        self.assertEqual((post['status'], post['url']), ('published', None))
        first = post['published_at']
        _, post = self.call('POST', f"/api/personal/{post['id']}/published", {'revision': 2, 'url': 'https://m.facebook.com/story.php?id=1'})
        self.assertEqual((post['url'], post['published_at']), ('https://m.facebook.com/story.php?id=1', first))
        _, post = self.call('POST', f"/api/personal/{post['id']}/draft", {'revision': 3})
        self.assertEqual((post['status'], post['url'], post['published_at']), ('draft', None, None))

    def test_rejects_empty_text_foreign_links_and_stale_revision(self):
        self.assertEqual(self.call('POST', '/api/personal', {'body': '   '})[0], 422)
        _, post = self.call('POST', '/api/personal', {'body': 'Текст'})
        for bad in ('http://www.facebook.com/x', 'https://t.me/channel/1', 'https://facebook.com.evil.example/x', 'https://notfacebook.com/x'):
            self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/published", {'revision': 1, 'url': bad})[0], 422, bad)
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/edit", {'revision': 7, 'fields': {'body': 'x'}})[0], 409)
        self.assertEqual(self.call('POST', '/api/personal/nope/edit', {'revision': 1, 'fields': {'body': 'x'}})[0], 404)

    def test_published_post_is_not_edited_here(self):
        _, post = self.call('POST', '/api/personal', {'body': 'Текст'})
        self.call('POST', f"/api/personal/{post['id']}/published", {'revision': 1})
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/edit", {'revision': 2, 'fields': {'body': 'другое'}})[0], 422)

    def test_delete(self):
        _, post = self.call('POST', '/api/personal', {'body': 'Текст'})
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/delete", {'revision': 1})[0], 200)
        view = self.call('GET', '/api/personal')[1]
        self.assertEqual((view['drafts'], view['published'], view['series']), ([], [], []))

    def test_personal_posts_never_reach_materials_picks_or_plan_by_themselves(self):
        self.call('POST', '/api/personal', {'body': 'Только для личного Facebook'})
        self.assertEqual(self.store.list(), [])
        self.assertNotIn('Только для личного Facebook', str(self.call('GET', '/api/picks')[1]))
        self.assertNotIn('Только для личного Facebook', str(self.call('GET', '/api/deliveries')[1]))
        self.assertNotIn('Только для личного Facebook', str(self.call('GET', '/api/plan')[1]))

    def test_old_posts_are_upgraded_to_title_and_body(self):
        with self.store.connect() as con:
            con.execute('INSERT INTO personal_posts VALUES(?,?)', ('old', json.dumps({'id': 'old', 'revision': 1, 'text': 'Старый текст', 'status': 'draft',
                        'created_at': '2026-12-12T10:00:00', 'updated_at': '2026-12-12T10:00:00', 'published_at': None, 'url': None})))
        from studio.personal import PersonalPosts
        post = PersonalPosts(self.store).get('old')
        self.assertEqual((post['title'], post['body'], post['ai_note'], post['langs'], 'text' in post), ('', 'Старый текст', False, ['ru'], False))

    def test_series_moves_to_personal_once_with_covers_and_leaves_picks(self):
        self.assertEqual(self.series(), {'created': 2, 'archived': 2})
        self.assertEqual(self.app.personal.import_series('nk-test'), {'created': 0, 'archived': 0})
        self.assertEqual(self.call('GET', '/api/picks')[1]['series'], [])
        _, view = self.call('GET', '/api/personal')
        [block] = view['series']
        self.assertEqual((block['title'], [p['group']['order'] for p in block['posts']]), ('Серия НК', [0, 1]))
        preview, one = block['posts']
        self.assertEqual(one['text'], 'Первый\n\nТекст один\n\n' + AI_NOTE['ru'])
        self.assertEqual(one['kk_text'], 'Бірінші\n\nБір мәтін\n\n' + AI_NOTE['kk'])
        self.assertEqual((one['langs'], preview['langs'], preview['kk_text']), (['ru', 'kk'], ['ru'], ''))
        code, cover = self.call('GET', f"/api/personal/{one['id']}/cover")
        self.assertEqual((code, base64.b64decode(cover['image'].split(',')[1])), (200, b'\xff\xd8cover1'))
        self.assertEqual(self.call('GET', f"/api/personal/{preview['id']}/attachment")[1]['name'], 'p.pdf')
        self.assertEqual(self.call('GET', f"/api/personal/{one['id']}/attachment")[0], 404)
        _, edited = self.call('POST', f"/api/personal/{one['id']}/edit", {'revision': 1, 'fields': {'kk_title': 'Бірінші ✅', 'kk_body': '📌 Қазақша'}})
        self.assertEqual((edited['kk_title'], edited['kk_body'], edited['title']), ('Бірінші ✅', '📌 Қазақша', 'Первый'))

    def test_series_already_published_is_not_moved(self):
        from studio.series import import_series
        src = Path(self.tmp.name) / 'src';src.mkdir();(src / 'c.jpg').write_bytes(b'\xff\xd8')
        import_series(self.store, {'slug': 'nk-x', 'title': 'X', 'posts': [{'order': 0, 'title': 'T', 'body': 'B', 'cover': 'c.jpg'}]}, src)
        m = self.store.list()[0]
        self.store.set_pick_plan(m['id'], '2026-12-20T10:00')
        with self.assertRaises(ValueError):
            self.app.personal.import_series('nk-x')
        self.assertEqual(self.call('GET', '/api/personal')[1]['series'], [])

    def connect_platforms(self, sent, fail=(), comments=None):
        class Client:
            accounts = [{'platform': 'facebook', 'verified': True, 'target': '1', 'token': 't'}]
            def add_comment(s, aid, platform, post_id, text):
                if comments is None or comments.get('fail'):
                    raise ValueError('Площадка не дала оставить комментарий')
                comments.setdefault('sent', []).append((platform, post_id, text));return 'c-' + platform
            def create_post(s, aid, platform, content, media=None, pending=None, text_format='plain', footer=None):
                if platform in fail:
                    raise ValueError('Площадка отказала')
                sent[platform] = (content, footer, media);return {'post_id': 'p-' + platform}
        accounts = [{'id': p, 'platform': p, 'name': p, 'remote_name': 'Тестовый канал', 'verified': True, 'key_present': True} for p in ('telegram', 'facebook', 'instagram')]
        self.app.accounts.public = lambda: {'accounts': accounts}
        self.app.accounts.client = lambda expected_revision=None: Client()

    def deliver(self, id, platforms):
        with patch('studio.cover.render_cover', return_value=b'drawn'), patch('studio.cover.host_on_facebook_page', return_value='https://cdn/c.jpg') as host:
            code, job = self.call('POST', f'/api/personal/{id}/deliver', {'platforms': platforms})
            self.app.pick_executor.submit(lambda: None).result()
        return code, job, host

    def test_series_post_goes_only_to_chosen_platforms_with_its_cover_both_languages(self):
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        sent = {};self.connect_platforms(sent)
        self.assertEqual([t['platform'] for t in self.call('GET', '/api/personal')[1]['targets']], ['telegram', 'facebook', 'instagram'])
        code, job, host = self.deliver(one['id'], ['telegram', 'instagram'])
        self.assertEqual(code, 202, job)
        self.assertEqual(set(sent), {'telegram', 'instagram'})
        self.assertEqual(host.call_args[0][2], b'\xff\xd8cover1')          # своя обложка серии, не нарисованная
        self.assertIn('🇰🇿 Бірінші', sent['telegram'][0]);self.assertEqual(sent['telegram'][1], AI_NOTE['ru'] + ' · ' + AI_NOTE['kk'])
        post = self.app.personal.get(one['id'])
        self.assertEqual({k: v['status'] for k, v in post['deliveries'].items()}, {'telegram': 'published', 'instagram': 'published'})
        self.assertEqual(post['status'], 'draft')                          # личный Facebook отдельно
        sent.clear();self.deliver(one['id'], ['telegram', 'facebook'])
        self.assertEqual(set(sent), {'facebook'})                          # дважды в один канал не уходит

    def test_long_post_kazakh_goes_as_first_comment_and_only_comment_is_retried(self):
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        post = self.app.personal.get(one['id'])
        self.app.personal.edit(one['id'], post['revision'], {'kk_body': 'Ұзақ қазақша мәтін. ' * 105})
        sent = {};comments = {'fail': True};self.connect_platforms(sent, comments=comments)
        self.deliver(one['id'], ['telegram', 'instagram'])
        d = self.app.personal.get(one['id'])['deliveries']
        self.assertEqual(d['instagram']['status'], 'published');self.assertEqual(d['instagram']['comment']['status'], 'failed')
        self.assertNotIn('🇰🇿', sent['instagram'][0]);self.assertNotIn('comment', d['telegram'])
        self.assertIn('🇰🇿', sent['telegram'][0])                          # в 4096 знаков Telegram оба языка влезли
        sent.clear();comments['fail'] = False
        with patch('studio.cover.render_cover', return_value=b'drawn'), patch('studio.cover.host_on_facebook_page', return_value='https://cdn/c.jpg'):
            self.assertEqual(self.call('POST', f"/api/personal/{one['id']}/retry", {'platform': 'instagram'})[0], 202)
            self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual(sent, {})                                          # пост повторно не ушёл
        self.assertEqual(len(comments['sent']), 1);self.assertEqual(comments['sent'][0][:2], ('instagram', 'p-instagram'))
        self.assertTrue(comments['sent'][0][2].startswith('🇰🇿 '))
        self.assertEqual(self.app.personal.get(one['id'])['deliveries']['instagram']['comment']['status'], 'published')

    def test_russian_only_choice_is_respected(self):
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        self.assertEqual(self.call('POST', f"/api/personal/{one['id']}/langs", {'langs': ['ru']})[0], 200)
        sent = {};self.connect_platforms(sent)
        self.deliver(one['id'], ['telegram'])
        self.assertNotIn('🇰🇿', sent['telegram'][0]);self.assertEqual(sent['telegram'][1], AI_NOTE['ru'])
        preview = self.call('GET', '/api/personal')[1]['series'][0]['posts'][0]
        self.assertEqual(self.call('POST', f"/api/personal/{preview['id']}/langs", {'langs': ['ru', 'kk']})[0], 422)

    def test_own_post_has_no_ai_line_and_skips_instagram_without_title(self):
        _, post = self.call('POST', '/api/personal', {'body': 'Мой текст'})
        sent = {};self.connect_platforms(sent)
        self.deliver(post['id'], ['telegram', 'instagram'])
        self.assertEqual(sent['telegram'][:2], ('Мой текст', None))
        d = self.app.personal.get(post['id'])['deliveries']
        self.assertEqual(d['instagram']['status'], 'failed');self.assertIn('заголовок', d['instagram']['error'])

    def test_failed_platform_can_be_retried_and_unknown_platform_rejected(self):
        _, post = self.call('POST', '/api/personal', {'title': 'Заголовок', 'body': 'Текст'})
        sent = {};self.connect_platforms(sent, fail=('telegram',))
        self.deliver(post['id'], ['telegram'])
        self.assertEqual(self.app.personal.get(post['id'])['deliveries']['telegram']['status'], 'failed')
        self.connect_platforms(sent)
        with patch('studio.cover.render_cover', return_value=b'x'), patch('studio.cover.host_on_facebook_page', return_value='https://cdn/c.jpg'):
            self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/retry", {'platform': 'telegram'})[0], 202)
            self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual(self.app.personal.get(post['id'])['deliveries']['telegram']['status'], 'published')
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/retry", {'platform': 'telegram'})[0], 422)
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/deliver", {'platforms': ['vk']})[0], 422)
        self.assertEqual(self.call('POST', f"/api/personal/{post['id']}/deliver", {'platforms': []})[0], 422)

    def test_own_post_with_title_gets_drawn_cover_same_as_sent(self):
        from studio.cover import STYLES
        from studio.posters import LAYOUTS, is_auto
        _, post = self.call('POST', '/api/personal', {'title': 'Мысль 🔥', 'body': 'Текст'})
        [view] = self.call('GET', '/api/personal')[1]['drafts']
        self.assertTrue(is_auto(view['cover_style']));self.assertFalse(view['cover_editable'])
        self.assertEqual(self.call('GET', '/api/personal')[1]['covers'], {**STYLES, **LAYOUTS})
        with patch('studio.cover.render_cover', side_effect=lambda title, style: (title + style).encode()) as draw:
            for _ in range(2):
                code, cover = self.call('GET', f"/api/personal/{post['id']}/cover")
            self.assertEqual((code, cover['title'], cover['style'], cover['name']), (200, 'Мысль 🔥', view['cover_style'], 'oblozhka.jpg'))
            self.assertEqual(base64.b64decode(cover['image'].split(',')[1]), ('Мысль 🔥' + view['cover_style']).encode())
            self.assertEqual(draw.call_count, 1)                           # второй раз из памяти
        sent = {};self.connect_platforms(sent)
        with patch('studio.cover.render_cover', return_value=b'drawn') as draw, patch('studio.cover.host_on_facebook_page', return_value='https://cdn/c.jpg'):
            self.call('POST', f"/api/personal/{post['id']}/deliver", {'platforms': ['instagram']})
            self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual((draw.call_args[0][0], draw.call_args[1]['style']), ('Мысль 🔥', view['cover_style']))   # уходит то, что было видно

    def test_drawn_cover_needs_title_and_never_replaces_own_cover(self):
        _, bare = self.call('POST', '/api/personal', {'body': 'Без заголовка'})
        [view] = self.call('GET', '/api/personal')[1]['drafts']
        self.assertIsNone(view['cover_style'])
        self.assertEqual(self.call('GET', f"/api/personal/{bare['id']}/cover")[0], 404)
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        self.assertIsNone(one['cover_style'])

    def test_any_post_cover_is_rebuilt_sent_and_returned(self):
        from studio.series import files_dir
        self.series()
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1];url = f"/api/personal/{one['id']}/"
        _, bare = self.call('POST', '/api/personal', {'body': 'Без заголовка'})
        self.assertEqual(self.call('GET', f"/api/personal/{bare['id']}/cover-form")[1]['fields']['h1'], '')
        self.assertEqual(self.call('POST', f"/api/personal/{bare['id']}/cover-options", {'fields': {'h1': ''}})[0], 422)
        fields = self.call('GET', url + 'cover-form')[1]['fields'];self.assertEqual(fields['h1'], 'Первый')
        with patch('studio.posters._shoot', return_value=b'sheet'):
            specs = self.call('POST', url + 'cover-options', {'fields': fields})[1]['specs']
        with patch('studio.posters._shoot', return_value=b'new'):
            code, view = self.call('POST', url + 'cover-choose', {'revision': one['revision'], 'spec': specs[0]})
        self.assertEqual((code, view['cover_chosen'], view['cover_outdated'], view['cover_editable']), (200, True, False, False))
        self.assertEqual((files_dir(self.store) / 'nk-test' / '01.jpg').read_bytes(), b'\xff\xd8cover1')     # файл серии цел
        sent = {};self.connect_platforms(sent)
        _, _, host = self.deliver(one['id'], ['telegram'])
        self.assertEqual(host.call_args[0][2], b'new')
        post = self.app.personal.get(one['id'])
        self.call('POST', url + 'edit', {'revision': post['revision'], 'fields': {'title': 'Другой', 'kk_title': 'Басқа'}})
        view = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1];self.assertTrue(view['cover_outdated'])
        code, view = self.call('POST', url + 'cover-restore', {'revision': view['revision']})
        self.assertEqual((code, view['cover'], view['cover_chosen']), (200, one['cover'], False))
        self.assertEqual(self.call('POST', url + 'cover-restore', {'revision': view['revision']})[0], 422)
        self.call('POST', url + 'published', {'revision': view['revision']})
        self.assertEqual(self.call('POST', url + 'cover-options', {'fields': fields})[0], 422)

    def test_rebuild_cover_through_series_tool(self):
        tool = Path(self.tmp.name) / 'cover_one.py'
        tool.write_text('''import json,sys
from pathlib import Path
saved=Path(__file__).with_name('saved.json')
base={'kind':'hero','h1':'Первый','hero':'537','label':'дефектов'}
cur={**base,**(json.loads(saved.read_text()) if saved.exists() else {})}
if sys.argv[1]=='show':print(json.dumps(cur))
else:
    ch=json.loads(sys.stdin.read())
    if ch.get('h1')=='':sys.exit('Заголовок обложки не может быть пустым')
    cur.update(ch);saved.write_text(json.dumps(ch));Path(sys.argv[3]).write_bytes(b'\\xff\\xd8new '+cur['h1'].encode());print(json.dumps(cur))
''')
        self.series(tool=tool)
        one = self.call('GET', '/api/personal')[1]['series'][0]['posts'][1]
        self.assertTrue(one['cover_editable'])
        self.assertEqual(self.call('GET', f"/api/personal/{one['id']}/cover-params")[1]['hero'], '537')
        code, params = self.call('POST', f"/api/personal/{one['id']}/cover", {'changes': {'h1': 'Новый', 'hero': '42'}})
        self.assertEqual((code, params['h1'], params['hero']), (200, 'Новый', '42'))
        image = base64.b64decode(self.call('GET', f"/api/personal/{one['id']}/cover")[1]['image'].split(',')[1])
        self.assertEqual(image, b'\xff\xd8new ' + 'Новый'.encode())
        from studio.series import files_dir
        self.assertEqual((files_dir(self.store) / 'nk-test' / '01.prev.jpg').read_bytes(), b'\xff\xd8cover1')
        code, err = self.call('POST', f"/api/personal/{one['id']}/cover", {'changes': {'h1': ''}})
        self.assertEqual(code, 422);self.assertIn('пустым', err['error'])
        self.assertEqual(self.call('POST', f"/api/personal/{one['id']}/cover", {'changes': {'kicker': 'x'}})[0], 422)
        _, own = self.call('POST', '/api/personal', {'body': 'Без серии'})
        self.assertEqual(self.call('POST', f"/api/personal/{own['id']}/cover", {'changes': {'h1': 'x'}})[0], 422)

    def test_single_post_with_poster_is_rebuilt_by_its_folder_tool(self):
        from studio.series import files_dir
        _, own = self.call('POST', '/api/personal', {'title': 'Отдельный', 'body': 'Текст'})
        folder = files_dir(self.store) / 'lichnoe';folder.mkdir(parents=True)
        (folder / 'a.jpg').write_bytes(b'\xff\xd8old')
        self.app.personal._change(own['id'], None, lambda p: p.update(cover='lichnoe/a.jpg'))
        view = self.call('GET', '/api/personal')[1]['drafts'][0]
        self.assertFalse(view['cover_editable'])                            # сборщика в папке ещё нет
        tool = folder / 'poster.py'
        tool.write_text('''import json,sys
from pathlib import Path
if sys.argv[1]=='show':print(json.dumps({'kind':'hero','h1':sys.argv[2]}))
else:
    ch=json.loads(sys.stdin.read());Path(sys.argv[3]).write_bytes(b'\\xff\\xd8'+sys.argv[2].encode());print(json.dumps({'kind':'hero',**ch}))
''')
        (folder / 'series.json').write_text(json.dumps({'cover_tool': str(tool)}))
        self.assertTrue(self.call('GET', '/api/personal')[1]['drafts'][0]['cover_editable'])
        self.assertEqual(self.call('GET', f"/api/personal/{own['id']}/cover-params")[1]['h1'], own['id'])
        self.assertEqual(self.call('POST', f"/api/personal/{own['id']}/cover", {'changes': {'h1': 'Новый'}})[1]['h1'], 'Новый')
        self.assertEqual((folder / 'a.jpg').read_bytes(), b'\xff\xd8' + own['id'].encode())
        self.assertEqual((folder / 'a.prev.jpg').read_bytes(), b'\xff\xd8old')


if __name__ == '__main__':
    unittest.main()


class KkCommentTests(unittest.TestCase):
    """Казахский текст первым комментарием, когда два языка не влезают (13.12.2026)."""
    def material(self, kk):
        return {'title': 'Заголовок', 'body': 'Русский текст', 'kk_body': kk, 'pick': {'kk_title': 'Тақырып', 'langs': ['ru', 'kk']}}

    def test_one_comment_with_ai_note_drops_note_when_tight_splits_only_as_last_resort(self):
        from studio.compose import kk_comment, AI_NOTE
        short = kk_comment(self.material('Мәтін'), 'instagram')
        self.assertEqual(short, ['🇰🇿 Тақырып\n\nМәтін\n\n' + AI_NOTE['kk']])
        tight = kk_comment(self.material('ә' * 2170), 'instagram')
        self.assertEqual(len(tight), 1);self.assertNotIn(AI_NOTE['kk'], tight[0]);self.assertLessEqual(len(tight[0]), 2200)
        long = kk_comment(self.material('сөз ' * 400 + '\n\n' + 'сөз ' * 400), 'instagram')
        self.assertGreater(len(long), 1);self.assertTrue(all(len(x) <= 2200 for x in long))
        self.assertEqual(kk_comment(self.material(''), 'instagram'), [])

    def test_native_comment_paths(self):
        from studio.native import NativeClient
        from studio.delivery import DeliveryRejected
        calls = []
        def transport(host, path, token, payload=None, write=False):
            calls.append((host, path, payload, write))
            if 'bad' in path:
                raise DeliveryRejected('Площадка не подтвердила запрос (HTTP 403)')
            return {'id': '555'}
        c = NativeClient([{'id': 'i', 'platform': 'instagram', 'target': '17', 'verified': True, 'token': 'EAAx'},
                          {'id': 'f', 'platform': 'facebook', 'target': '1', 'verified': True, 'token': 'EAAy'}], transport=transport)
        self.assertEqual(c.add_comment('i', 'instagram', '99', 'Мәтін'), '555')
        self.assertEqual(calls[-1], ('graph.facebook.com', '/v25.0/99/comments', {'message': 'Мәтін'}, True))
        self.assertEqual(c.add_comment('f', 'facebook', '1_2', 'Мәтін'), '555')
        self.assertEqual(calls[-1][1], '/v25.0/1_2/comments')
        with self.assertRaises(DeliveryRejected) as e:
            c.add_comment('i', 'instagram', '../bad', 'x')
        with self.assertRaises(DeliveryRejected) as e:
            c._call = lambda *a, **k: (_ for _ in ()).throw(DeliveryRejected('HTTP 403'))
            c.add_comment('i', 'instagram', '99', 'x')
        self.assertIn('instagram_manage_comments', str(e.exception))

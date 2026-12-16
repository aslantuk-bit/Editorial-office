from unittest.mock import patch
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from studio.morning import MorningPicks, MorningError, ask
from studio.store import Store
from studio.scheduler import Scheduler

SOURCE_TEXT = 'Мажилис принял закон. ' * 40


class Fake:
    """A model that answers by schema; `fail` first calls raise."""
    def __init__(self, fail=0, name='m'):
        self.fail = fail;self.calls = [];self.name = name;self.config = {}
    def complete(self, messages, schema=None):
        self.calls.append(schema)
        if self.fail:
            self.fail -= 1
            raise ValueError('Не удалось получить ответ Claude')
        keys = schema['required']
        if keys == ['picks']:
            import json
            urls = [p['url'] for p in json.loads(messages[-1]['content'].split('Материалы:\n', 1)[1])]
            return {'picks': [{'url': u, 'category': 'life', 'angle': 'мысль'} for u in urls[:3]]}
        if keys == ['title', 'body']:
            return {'title': 'Заголовок ' + self.name, 'body': 'Пост ' * 80}
        if keys == ['items', 'title', 'body']:
            return {'items': [{'claim': 'Закон бьёт по ИП', 'verdict': 'ok', 'why': '', 'fix': ''},
                              {'claim': 'Штраф вырастет вдвое', 'verdict': 'weak', 'why': 'В источнике нет суммы', 'fix': 'Убрать цифру'}],
                    'title': 'Заголовок поправлен', 'body': 'Пост поправлен ' * 50}
        if keys == ['items', 'context', 'counter', 'title', 'body']:
            return {'items': [{'claim': 'Проект принят', 'verdict': 'wrong', 'why': 'Он только в Мажилисе', 'fix': 'Писать «проект»', 'urls': ['https://parlam.kz/a', 'https://evil.example/made-up']},
                              {'claim': 'Закон бьёт по ИП', 'verdict': 'ok', 'why': '', 'fix': '', 'urls': []}],
                    'context': [{'fact': 'Минюст против', 'url': 'https://adilet.zan.kz/b'}, {'fact': 'Выдумка', 'url': 'https://nowhere.kz'}],
                    'counter': 'Норма временная — на год', 'title': 'Заголовок расследован', 'body': 'Пост расследован ' * 50}
        if keys == ['title', 'body', 'fixes']:
            return {'title': 'Заголовок', 'body': 'Пост исправлен ' * 50, 'fixes': ['дата']}
        return {'kk_title': 'Тақырып', 'kk_body': 'Пост kk', 'en_title': 'Title', 'en_body': 'Post en'}


def bank(n=4):
    return {f'https://example.kz/news/{i}': {'url': f'https://example.kz/news/{i}', 'title': f'Закон о данных {i}',
                                              'published_at': datetime.now(timezone.utc).isoformat(), 'source_id': f's{i}'}
            for i in range(n)}


class MorningTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / 's.sqlite')
        self.store.set_setting('candidate_bank', bank())
        self.reader = lambda url: {'id': url, 'url': url, 'title': 't', 'text': SOURCE_TEXT}
    def tearDown(self):
        self.dir.cleanup()
    def service(self, writer=None, checker=None, selector=None):
        return MorningPicks(self.store, writer or Fake(), checker or Fake(), selector or Fake(),
                            reader=self.reader, sleep=lambda s: None)

    def test_long_draft_gets_one_shortening_pass(self):
        class Long(Fake):
            def complete(self, messages, schema=None):
                self.calls.append(messages[-1]['content'][:40])
                return {'title': 'З', 'body': ('Длинно ' * 200) if len(self.calls) == 1 else 'Коротко ' * 60}
        w = Long();svc = self.service(writer=w)
        post = svc.write({'url': 'https://x.kz/a', 'text': SOURCE_TEXT}, 'мысль', [])
        self.assertLessEqual(len(post['body']), 1000);self.assertEqual(len(w.calls), 2)
        self.assertTrue(w.calls[1].startswith('Пост слишком длинный'))
    def test_short_draft_is_not_touched(self):
        w = Fake();post = self.service(writer=w).write({'url': 'https://x.kz/a', 'text': SOURCE_TEXT}, 'мысль', [])
        self.assertEqual(len(w.calls), 1);self.assertLess(len(post['body']), 1000)
    def test_three_posts_with_translations_and_quiet_fixes(self):
        result = self.service().run('2026-12-02', 'run1')
        self.assertEqual(len(result['material_ids']), 3)
        m = self.store.get(result['material_ids'][0])
        self.assertTrue(m['body'].startswith('Пост исправлен'))
        self.assertEqual(m['kk_body'], 'Пост kk');self.assertEqual(m['pick']['en_title'], 'Title')
        self.assertEqual(m['pick']['fixes'], ['дата'])
        self.assertEqual(m['status'], 'draft')

    def test_used_and_rejected_topics_are_not_offered_again(self):
        first = self.service().run('2026-12-02', 'run1')
        self.assertEqual(len(first['material_ids']), 3)
        # one fresh topic is left: it is picked, the used ones are not
        second = self.service().run('2026-12-03', 'run2')
        self.assertEqual(len(second['material_ids']), 1)
        with self.assertRaises(MorningError):
            self.service().run('2026-12-04', 'run3')

    def test_writer_retries_then_succeeds(self):
        writer = Fake(fail=2)
        result = self.service(writer=writer).run('2026-12-02', 'run1')
        self.assertEqual(len(result['material_ids']), 3)

    def test_topic_choice_falls_back_to_writer_model(self):
        result = self.service(selector=Fake(fail=99)).run('2026-12-02', 'run1')
        self.assertEqual(len(result['material_ids']), 3)

    def test_writer_down_fails_the_run_without_sonnet_writing(self):
        selector = Fake()
        with self.assertRaises(MorningError):
            self.service(writer=Fake(fail=999), selector=selector).run('2026-12-02', 'run1')
        self.assertNotIn(['title', 'body'], [s['required'] for s in selector.calls if s])

    def test_checker_that_guts_the_post_is_ignored(self):
        class Gutter(Fake):
            def complete(self, messages, schema=None):
                if schema['required'] == ['title', 'body', 'fixes']:
                    return {'title': 'x', 'body': 'коротко', 'fixes': ['всё']}
                return super().complete(messages, schema)
        result = self.service(checker=Gutter()).run('2026-12-02', 'run1')
        m = self.store.get(result['material_ids'][0])
        self.assertTrue(m['body'].startswith('Пост Пост'))

    def test_publish_and_simpler(self):
        result = self.service().run('2026-12-02', 'run1')
        mid = result['material_ids'][0];m = self.store.get(mid)
        post, fixes, langs = self.service(writer=Fake(name='проще')).simpler(m)
        m = self.store.update_pick(mid, m['revision'], {'title': post['title'], 'body': post['body'], 'kk_body': langs['kk_body']})
        published = self.store.publish_pick(mid, m['revision'])
        self.assertEqual(published['status'], 'approved')
        self.assertTrue(published['pick']['published_at'])
        with self.assertRaises(ValueError):
            self.store.update_pick(mid, published['revision'], {'body': 'x'})

    def test_each_morning_post_gets_its_own_manner_and_cover(self):
        from studio.morning import MANNERS
        from studio.posters import is_auto
        class Chooser(Fake):
            def complete(self, messages, schema=None):
                if schema['required'] == ['picks']:
                    import json
                    urls = [p['url'] for p in json.loads(messages[-1]['content'].split('Материалы:\n', 1)[1])]
                    return {'picks': [{'url': u, 'category': 'life', 'angle': 'мысль', 'manner': 'cold'} for u in urls[:3]]}
                return super().complete(messages, schema)
        w = Fake()
        ids = self.service(writer=w, selector=Chooser()).run('2026-12-02', 'run1')['material_ids']
        picks = [self.store.get(i)['pick'] for i in ids]
        self.assertEqual(len({p['manner'] for p in picks}), 3);self.assertIn('cold', [p['manner'] for p in picks])
        for part in (0, 1):      # в одном утре не повторяются ни образ, ни цвет
            self.assertEqual(len({p['cover'].split(':')[part] for p in picks}), 3)
        self.assertTrue(all(p['manner'] in MANNERS and is_auto(p['cover']) for p in picks))

    def test_next_morning_avoids_recent_manners_and_covers(self):
        svc = self.service()
        first = [self.store.get(i)['pick'] for i in svc.run('2026-12-02', 'run1')['material_ids']]
        self.store.set_setting('candidate_bank', {f'https://example.kz/more/{i}': {'url': f'https://example.kz/more/{i}', 'title': f'Суд {i}',
                               'published_at': datetime.now(timezone.utc).isoformat(), 'source_id': f'm{i}'} for i in range(4)})
        second = [self.store.get(i)['pick'] for i in self.service().run('2026-12-03', 'run2')['material_ids']]
        self.assertFalse({p['manner'] for p in first} & {p['manner'] for p in second})
        self.assertFalse({p['cover'].split(':')[0] for p in first} & {p['cover'].split(':')[0] for p in second})

    def test_manner_reaches_the_writer_prompt(self):
        from studio.morning import MANNERS
        class Spy(Fake):
            def complete(self, messages, schema=None):
                if schema['required'] == ['title', 'body']:
                    self.seen = messages[0]['content']
                return super().complete(messages, schema)
        w = Spy();self.service(writer=w).write({'url': 'https://x.kz/a', 'text': SOURCE_TEXT}, 'мысль', [], 'questions')
        self.assertIn('«' + MANNERS['questions'][0] + '»', w.seen);self.assertNotIn(MANNERS['alarm'][2][:40], w.seen)

    def test_law_topic_is_reserved_one_place_of_three(self):
        """A draft or a fresh law gets one of three posts even if the model passes it over."""
        b = bank(6)
        law = 'https://example.kz/news/law'
        b[law] = {'url': law, 'title': 'Мажилис одобрил законопроект о защите прав потребителей',
                  'published_at': (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(), 'source_id': 'parl'}
        self.store.set_setting('candidate_bank', b)
        class Skip(Fake):
            def complete(self, messages, schema=None):
                if schema['required'] == ['picks']:
                    import json
                    packets = json.loads(messages[-1]['content'].split('Материалы:\n', 1)[1])
                    self.packets = packets
                    return {'picks': [{'url': p['url'], 'category': 'life', 'angle': 'мысль', 'manner': 'short'}
                                      for p in packets if not p.get('law')][:3]}
                return super().complete(messages, schema)
        s = Skip();result = self.service(selector=s).run('2026-12-10', 'run1')
        self.assertTrue(any(p.get('law') for p in s.packets))
        made = [self.store.get(i) for i in result['material_ids']]
        self.assertEqual(len(made), 3)
        lawpost = [m for m in made if m['origin_url'].endswith('/law')]
        self.assertEqual(len(lawpost), 1)
        self.assertEqual(lawpost[0]['pick']['manner'], 'audit')
        self.assertIn('коллизи', lawpost[0]['angle'])
    def test_no_law_topics_means_no_forced_pick(self):
        result = self.service().run('2026-12-10', 'run1')
        made = [self.store.get(i) for i in result['material_ids']]
        self.assertEqual(len(made), 3)
        self.assertFalse(any(m['pick']['manner'] == 'audit' and 'коллизи' in (m.get('angle') or '') for m in made))
    def test_law_topic_detection(self):
        from studio.morning import is_law_topic
        for title in ('Мажилис одобрил законопроект о связи', 'В Трудовом кодексе появится понятие', 'Проект закона о платформенной занятости',
                      'Президент подписал закон о медиации', 'Поправки в Налоговый кодекс вступают в силу', 'Заң жобасы Мәжілісте қаралды'):
            self.assertTrue(is_law_topic({'title': title}), title)
        for title in ('Курс тенге укрепился', 'Apple оштрафовали в ЕС на 500 млн евро', 'Суд арестовал имущество чиновника'):
            self.assertFalse(is_law_topic({'title': title}), title)
    def test_ask_tries_each_model(self):
        sleeps = []
        a, b = Fake(fail=99), Fake()
        self.assertEqual(ask([a, b], [], {'required': ['title', 'body']}, sleep=sleeps.append)['title'], 'Заголовок m')
        self.assertEqual(len(a.calls), 3);self.assertEqual(sleeps, [20, 90])


class PicksAPITests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from studio.server import Application
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'db');self.store.set_setting('candidate_bank', bank())
        self.app = Application(self.store)
        self.app.model_pair = lambda *a, **k: (Fake(), Fake())
        self.app.search_model = lambda *a, **k: Fake()
        self.app.research.run = lambda *a, **k: {'candidates': [], 'persisted': True}
        self.patch = patch('studio.morning.read_source', lambda url, prefer_article=False: {'id': url, 'url': url, 'title': 't', 'text': SOURCE_TEXT})
        self.patch.start()
    def tearDown(self):
        self.patch.stop();self.app.executor.shutdown(wait=True);self.app.pick_executor.shutdown(wait=True);self.app.investigate_executor.shutdown(wait=True);self.tmp.cleanup()
    def test_cover_preview_renders_title_once(self):
        from unittest.mock import patch
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        with patch('studio.cover.render_cover', return_value=b'jpeg') as draw:
            s1, r1 = self.app.dispatch('GET', '/api/picks/' + m['id'] + '/cover', {})
            s2, r2 = self.app.dispatch('GET', '/api/picks/' + m['id'] + '/cover', {})
        self.assertEqual((s1, r1['title'], r1['image']), (200, m['title'], 'data:image/jpeg;base64,anBlZw=='))
        self.assertEqual(r2, r1);draw.assert_called_once_with(m['title'], style=m['cover_style'])
    def test_rebuilt_cover_becomes_own_cover_and_can_be_returned(self):
        from unittest.mock import patch
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0];url = '/api/picks/' + m['id']
        form = self.app.dispatch('GET', url + '/cover-form', {})[1]
        self.assertFalse(form['chosen']);self.assertTrue(form['fields']['h1'])
        with patch('studio.posters._shoot', return_value=b'sheet') as shoot:
            status, r = self.app.dispatch('POST', url + '/cover-options', {'fields': {**form['fields'], 'hero': '42'}, 'page': 0})
        self.assertEqual((status, len(r['specs']), shoot.call_count), (200, 9, 1))
        with patch('studio.posters._shoot', return_value=b'chosen'):
            status, changed = self.app.dispatch('POST', url + '/cover-choose', {'revision': m['revision'], 'spec': r['specs'][4]})
            self.assertEqual(self.app.dispatch('POST', url + '/cover-choose', {'revision': m['revision'], 'spec': r['specs'][4]})[0], 409)
        self.assertEqual((status, changed['pick']['cover_spec'], changed['title'], changed['body']), (200, r['specs'][4], m['title'], m['body']))
        with patch('studio.cover.render_cover', side_effect=AssertionError('не рисовать')):
            got = self.app.dispatch('GET', url + '/cover', {})[1]
        view = next(x for x in self.app.dispatch('GET', '/api/picks', {})[1]['waiting'] if x['id'] == m['id'])
        self.assertEqual((got['image'], got['style']), ('data:image/jpeg;base64,Y2hvc2Vu', view['cover_style']))   # карточка перечитает
        from studio.series import cover_jpeg
        self.assertEqual(cover_jpeg(self.store, self.store.get(m['id'])), b'chosen')                               # это же уйдёт на площадки
        status, back = self.app.dispatch('POST', url + '/cover-restore', {'revision': changed['revision']})
        self.assertEqual(status, 200);self.assertEqual({k for k in back['pick'] if k.startswith('cover_')}, set())
    def test_plan_routes(self):
        from datetime import timedelta
        from studio.plan import local_now
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        at = (local_now() + timedelta(days=1)).strftime('%Y-%m-%dT') + '09:30'
        status, _ = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/plan', {'at': at})
        self.assertEqual(status, 200)
        status, week = self.app.dispatch('GET', '/api/plan/week/' + at[:10], {})
        self.assertEqual(status, 200);self.assertIn(m['id'], [i['id'] for d in week['days'] for i in d['items']])
        self.assertEqual(self.app.dispatch('POST', '/api/plan/template', {'slots': {'1': ['09:30']}})[1], {'template': {'1': ['09:30']}})
        self.assertEqual(self.app.dispatch('GET', '/api/plan/week/bad', {})[0], 422)
    def test_bilingual_post_and_instagram_limit_fallback(self):
        sent = {};comments = []
        class Client:
            accounts = [{'platform': 'facebook', 'verified': True, 'target': '1', 'token': 't'}]
            def create_post(s, aid, platform, content, media=None, pending=None, text_format='plain', footer=None):
                sent[platform] = (content, footer);return {'post_id': '7'}
            def add_comment(s, aid, platform, post_id, text):
                comments.append((platform, post_id, text));return 'c1'
        accounts = [{'id': p, 'platform': p, 'name': p, 'verified': True, 'key_present': True} for p in ('telegram', 'instagram')]
        self.app.accounts.public = lambda: {'accounts': accounts}
        self.app.accounts.client = lambda expected_revision=None: Client()
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        self.store.update_pick(m['id'], m['revision'], {'kk_body': 'Қазақша мәтін ' * 120})
        self.assertEqual(self.app.dispatch('POST', '/api/picks/' + m['id'] + '/langs', {'langs': ['ru', 'kk']})[0], 200)
        m = self.store.get(m['id'])
        with patch('studio.cover.render_cover', return_value=b'j'), patch('studio.cover.host_on_facebook_page', return_value='https://cdn/x.jpg'):
            self.app.dispatch('POST', '/api/picks/' + m['id'] + '/publish', {'revision': m['revision']})
            self.app.pick_executor.submit(lambda: None).result()
        self.assertIn('🇰🇿', sent['telegram'][0]);self.assertIn('·', sent['telegram'][1])
        self.assertNotIn('🇰🇿', sent['instagram'][0])
        d = self.store.get(m['id'])['pick']['deliveries']
        # Instagram: русский постом, казахский — одним первым комментарием (13.12.2026)
        self.assertEqual((d['telegram']['langs'], d['instagram']['langs']), (['ru', 'kk'], ['ru', 'kk']))
        self.assertEqual(d['instagram']['comment'], {'status': 'published', 'ids': ['c1']})
        self.assertEqual(len(comments), 1);self.assertEqual(comments[0][:2], ('instagram', '7'))
        self.assertTrue(comments[0][2].startswith('🇰🇿 '));self.assertIn('Қазақша мәтін', comments[0][2]);self.assertNotIn('Қазақша', sent['instagram'][0])
        self.assertNotIn('comment', d['telegram'])
    def test_more_picks_then_publish_simpler_dismiss(self):
        status, job = self.app.dispatch('POST', '/api/picks', {})
        self.assertEqual(status, 202, job)
        self.app.executor.submit(lambda: None).result()
        status, view = self.app.dispatch('GET', '/api/picks', {})
        self.assertEqual(len(view['waiting']), 3, view)
        a, b, c = view['waiting']
        status, done = self.app.dispatch('POST', '/api/picks/' + a['id'] + '/publish', {'revision': a['revision']})
        self.assertEqual((status, done['status']), (200, 'approved'))
        status, job = self.app.dispatch('POST', '/api/picks/' + b['id'] + '/simpler', {'revision': b['revision']})
        self.assertEqual(status, 202, job);self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual(self.store.get(b['id'])['pick']['rewrites'], 1)
        status, gone = self.app.dispatch('POST', '/api/picks/' + c['id'] + '/dismiss', {'revision': c['revision']})
        self.assertEqual(status, 200, gone);self.assertTrue(gone['archived_at'])
        from studio.projects import rejected_urls
        self.assertIn(c['origin_url'], rejected_urls(self.store))
        view = self.app.dispatch('GET', '/api/picks', {})[1]
        self.assertEqual([m['id'] for m in view['waiting']], [b['id']])
        # опубликованный пост уходит из «Подборки» (06.12.2026): он в «Библиотеке» → «Опубликованные»
        if self.store.get(a['id'])['pick'].get('published_at'):self.assertEqual(view['chosen'], [])
        else:self.assertEqual([m['id'] for m in view['chosen']], [a['id']])
        # a second manual run the same day gets its own record and the one topic left
        status, job = self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        self.assertIn('+', job['day']);self.assertEqual(len(self.app.dispatch('GET', '/api/picks', {})[1]['waiting']), 2)

    def test_rephrase_modes_and_arguments_check_with_fix(self):
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        before = self.store.get(m['id'])['pick']['manner']
        status, job = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/rephrase', {'revision': m['revision'], 'mode': 'other'})
        self.assertEqual(status, 202, job);self.app.pick_executor.submit(lambda: None).result()
        after = self.store.get(m['id'])
        self.assertEqual(after['pick']['rewrites'], 1);self.assertNotEqual(after['pick']['manner'], before)
        status, job = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/rephrase', {'revision': after['revision'], 'mode': 'simpler'})
        self.assertEqual(status, 202, job);self.app.pick_executor.submit(lambda: None).result()
        shorter = self.store.get(m['id'])
        self.assertEqual(shorter['pick']['manner'], after['pick']['manner']);self.assertEqual(shorter['pick']['rewrites'], 2)
        for bad in ('poem', 'shorter'):
            status, _ = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/rephrase', {'revision': shorter['revision'], 'mode': bad})
            self.assertEqual(status, 422)
        # проверка доводов: итог в посте, исправление по кнопке, перевод обновляется
        status, job = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments', {'revision': shorter['revision']})
        self.assertEqual(status, 202, job);self.app.pick_executor.submit(lambda: None).result()
        checked = self.store.get(m['id']);args = checked['pick']['arguments']
        self.assertEqual([i['verdict'] for i in args['items']], ['ok', 'weak'])
        self.assertEqual(args['fixed']['title'], 'Заголовок поправлен');self.assertEqual(checked['body'], shorter['body'])
        status, fixed = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments-apply', {'revision': checked['revision']})
        self.assertEqual(status, 200, fixed);self.assertTrue(fixed['body'].startswith('Пост поправлен'))
        self.assertIsNone(fixed['pick']['arguments']['fixed'])
        self.app.pick_executor.submit(lambda: None).result()
        status, again = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments-apply', {'revision': self.store.get(m['id'])['revision']})
        self.assertEqual(status, 422)
    def test_investigate_searches_twice_and_keeps_only_found_links(self):
        class Searcher:
            def __init__(s):s.calls=[]
            def search(s, brief, title, url, *, gaps=None, max_searches=4, deadline=None):
                s.calls.append((brief[:40], max_searches))
                return {'summary': 'Проект во втором чтении. Минюст против.', 'queries': ['проект закона'],
                        'sources': [{'url': 'https://parlam.kz/a', 'title': 'Мажилис'}, {'url': 'https://adilet.zan.kz/b', 'title': 'Әділет'}]}
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        searcher = Searcher();self.app.search_model = lambda *a, **k: searcher
        status, job = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments', {'revision': m['revision'], 'deep': True})
        self.assertEqual(status, 202, job);self.app.investigate_executor.submit(lambda: None).result()
        self.assertEqual(len(searcher.calls), 2);self.assertTrue(all(n == 8 for _, n in searcher.calls))
        a = self.store.get(m['id'])['pick']['arguments']
        self.assertEqual(a['mode'], 'deep');self.assertEqual(a['items'][0]['verdict'], 'wrong')
        self.assertEqual(a['items'][0]['urls'], ['https://parlam.kz/a'])          # выдуманная ссылка отброшена
        self.assertEqual([c['url'] for c in a['context']], ['https://adilet.zan.kz/b', ''])
        self.assertNotIn('—', a['counter']);self.assertEqual(a['fixed']['title'], 'Заголовок расследован')
        self.assertEqual(len(a['pages']), 2)
        view = self.app.dispatch('GET', '/api/picks', {})[1]['waiting']
        self.assertTrue(next(v for v in view if v['id'] == m['id'])['arguments_fresh'])
        status, _ = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments', {'revision': self.store.get(m['id'])['revision'], 'deep': 'yes'})
        self.assertEqual(status, 422)
    def test_investigate_without_web_search_fails_clearly(self):
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        status, job = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments', {'revision': m['revision'], 'deep': True})
        self.assertEqual(status, 202, job);self.app.investigate_executor.submit(lambda: None).result()
        self.assertNotIn('arguments', self.store.get(m['id'])['pick'])
    def test_arguments_fix_refused_after_text_changed(self):
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments', {'revision': m['revision']});self.app.pick_executor.submit(lambda: None).result()
        m = self.store.get(m['id'])
        self.app.dispatch('POST', '/api/picks/' + m['id'] + '/edit', {'revision': m['revision'], 'lang': 'ru', 'title': m['title'], 'body': 'Свой текст автора ' * 20})
        self.app.pick_executor.submit(lambda: None).result()
        m = self.store.get(m['id'])
        status, _ = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/arguments-apply', {'revision': m['revision']})
        self.assertEqual(status, 409)


class PickEditTests(PicksAPITests):
    def test_author_edit_retranslates_and_language_edit_stays(self):
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        status, saved = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/edit', {'revision': m['revision'], 'lang': 'ru', 'title': 'Мой заголовок 🚨', 'body': 'Мой текст ☝️'})
        self.assertEqual(status, 200, saved)
        self.app.pick_executor.submit(lambda: None).result()
        after = self.store.get(m['id'])
        self.assertEqual((after['title'], after['body']), ('Мой заголовок 🚨', 'Мой текст ☝️'))
        self.assertEqual(after['kk_body'], 'Пост kk');self.assertTrue(after['pick']['edited_by_author'])
        status, kk = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/edit', {'revision': after['revision'], 'lang': 'kk', 'title': 'Менің тақырыбым', 'body': 'Менің мәтінім'})
        self.assertEqual(status, 200, kk);self.assertEqual(self.store.get(m['id'])['pick']['kk_title'], 'Менің тақырыбым')
        self.assertEqual(self.store.get(m['id'])['body'], 'Мой текст ☝️')
        status, err = self.app.dispatch('POST', '/api/picks/' + m['id'] + '/edit', {'revision': kk['revision'], 'lang': 'ru', 'title': ' ', 'body': 'x'})
        self.assertEqual(status, 422)


class PickDeliveryTests(PicksAPITests):
    def test_publish_sends_to_each_connected_platform_once(self):
        from studio.delivery import DeliveryRejected
        from studio.morning import AI_NOTE
        sent = [];notes = []
        class Client:
            accounts = []
            def create_post(s, aid, platform, content, media=None, pending=None, text_format='plain', footer=None):
                sent.append((platform, content.split('\n')[0]));notes.append(footer)
                if platform == 'facebook':raise DeliveryRejected('Нет прав')
                return {'post_id': '7', 'platform': platform}
        accounts = [{'id': 't', 'platform': 'telegram', 'name': 'Канал', 'verified': True, 'key_present': True},
                    {'id': 'f', 'platform': 'facebook', 'name': 'Стр', 'verified': True, 'key_present': True},
                    {'id': 'i', 'platform': 'instagram', 'name': 'IG', 'verified': True, 'key_present': True}]
        self.app.accounts.public = lambda: {'accounts': accounts}
        self.app.accounts.client = lambda expected_revision=None: Client()
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        self.app.dispatch('POST', '/api/picks/' + m['id'] + '/publish', {'revision': m['revision']})
        self.app.pick_executor.submit(lambda: None).result()
        d = self.store.get(m['id'])['pick']['deliveries']
        self.assertEqual((d['telegram']['status'], d['facebook']['status'], d['instagram']['status']), ('published', 'failed', 'skipped'))
        self.assertEqual(sent, [('telegram', m['title']), ('facebook', m['title'])])
        self.assertEqual(set(notes), {AI_NOTE['ru']})
        # retry sends only where it failed
        self.app.dispatch('POST', '/api/picks/' + m['id'] + '/publish', {'revision': 0})
        self.app.pick_executor.submit(lambda: None).result()
        self.assertEqual([p for p, _ in sent], ['telegram', 'facebook', 'facebook'])


class RetryTests(unittest.TestCase):
    def test_failed_morning_is_retried_after_40_minutes_up_to_three_times(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / 's.sqlite')
            store.set_setting('daily_schedule', {'enabled': True, 'time': '08:00', 'weekdays': [0, 1, 2, 3, 4, 5, 6], 'cloud_consent': {}})
            started = []
            class App:
                def __init__(s):s.store = store
                def config(s):return {'roles': {}, 'providers': [], 'model': {}}
                def start_daily(s, **kw):
                    started.append(kw);return {'id': 'j', 'status': 'queued'}
            sched = Scheduler(App())
            at = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)  # 09:00 Almaty
            failed_at = (at - timedelta(minutes=10)).isoformat()
            store.reserve_daily('2026-12-02', 'x')
            store.update_daily({'id': 'x', 'day': '2026-12-02', 'status': 'failed', 'created_at': failed_at, 'updated_at': failed_at})
            sched.retry(at);self.assertEqual(started, [])
            sched.retry(at + timedelta(minutes=31));self.assertEqual(len(started), 1)
            self.assertTrue(started[0]['force'])
            for i in range(5):
                sched.retry(at + timedelta(hours=1 + i))
            self.assertEqual(len(started), 3)


if __name__ == '__main__':
    unittest.main()


class NoDashTests(unittest.TestCase):
    def test_model_pass_then_mechanical_fallback(self):
        from studio.morning import MorningPicks, nodash
        class Fixer(Fake):
            def complete(self, messages, schema=None):
                self.calls.append(1)
                import json
                texts = json.loads(messages[-1]['content'])
                return {k: v.replace(' — ', ': ') if k == 'body' else v for k, v in texts.items()}
        store = Store(Path(tempfile.mkdtemp()) / 'db')
        w = Fixer();svc = MorningPicks(store, w, Fake(), Fake(), sleep=lambda s: None)
        post, langs = svc.undash({'title': 'Итог — ноль', 'body': 'Закон — шутка'}, {'kk_title': 'Т', 'kk_body': 'Заң — әзіл', 'en_title': '', 'en_body': ''})
        self.assertEqual(post, {'title': 'Итог - ноль', 'body': 'Закон: шутка'})
        self.assertEqual(langs['kk_body'], 'Заң - әзіл');self.assertEqual(len(w.calls), 1)
        clean = MorningPicks(store, Fake(), Fake(), Fake(), sleep=lambda s: None)
        self.assertEqual(clean.undash({'title': 'А', 'body': 'Б'}, {'kk_title': '', 'kk_body': '', 'en_title': '', 'en_body': ''})[0], {'title': 'А', 'body': 'Б'})
        self.assertEqual(nodash('2024–2025'), '2024-2025')

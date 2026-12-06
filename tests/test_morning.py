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
        self.patch.stop();self.app.executor.shutdown(wait=True);self.app.pick_executor.shutdown(wait=True);self.tmp.cleanup()
    def test_cover_preview_renders_title_once(self):
        from unittest.mock import patch
        self.app.dispatch('POST', '/api/picks', {});self.app.executor.submit(lambda: None).result()
        m = self.app.dispatch('GET', '/api/picks', {})[1]['waiting'][0]
        with patch('studio.cover.render_cover', return_value=b'jpeg') as draw:
            s1, r1 = self.app.dispatch('GET', '/api/picks/' + m['id'] + '/cover', {})
            s2, r2 = self.app.dispatch('GET', '/api/picks/' + m['id'] + '/cover', {})
        self.assertEqual((s1, r1['title'], r1['image']), (200, m['title'], 'data:image/jpeg;base64,anBlZw=='))
        self.assertEqual(r2, r1);draw.assert_called_once_with(m['title'])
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
        sent = {}
        class Client:
            accounts = [{'platform': 'facebook', 'verified': True, 'target': '1', 'token': 't'}]
            def create_post(s, aid, platform, content, media=None, pending=None, text_format='plain', footer=None):
                sent[platform] = (content, footer);return {'post_id': '7'}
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
        self.assertEqual((d['telegram']['langs'], d['instagram']['langs']), (['ru', 'kk'], ['ru']));self.assertIn('note', d['instagram'])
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

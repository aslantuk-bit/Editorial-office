import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.store import Store
from studio.translations import Translations


class Model:
    def __init__(self, respond):
        self.respond = respond
        self.requests = []

    def complete(self,messages,schema=None):
        payload = json.loads(messages[-1]['content'])
        self.requests.append(payload)
        return self.respond(payload)


class TranslationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / 'studio.db')
        self.service = Translations(self.store)
        self.url = 'https://example.org/story'

    def test_headline_cache_follows_exact_title_and_keeps_original_on_refresh(self):
        original = {'url': self.url, 'title': 'New bill passes'}
        russian = {'title': 'Суд рассмотрел дело'}
        kazakh = {'title': 'Қазақстан жаңалықтары'}
        tagged_ru = {'title': 'OpenAI', 'language': 'ru-RU'}
        tagged_kk = {'title': 'Астана туралы хабар', 'source_language': 'kk'}
        candidates = [original, russian, kazakh, tagged_ru, tagged_kk]
        self.assertEqual([c['title'] for c in self.service.needs_headlines(candidates)],
                         [original['title'], kazakh['title'], tagged_kk['title']])
        model = Model(lambda payload: {'translations': [
            {'id': entry['id'], 'title_ru': 'Законопроект принят'} for entry in payload['headlines']
        ]})
        rows = self.service.translate_headlines(model, [original, dict(original, url='https://example.com/other')])
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(len(model.requests[0]['headlines']), 1)
        self.assertEqual(original, {'url': self.url, 'title': 'New bill passes'})
        self.assertEqual(rows[1]['title_original'], original['title'])
        self.assertEqual(rows[1]['title_display'], 'Законопроект принят')
        self.assertEqual(self.service.enrich([dict(original, title='New vote planned')])[0]['translation_status'], 'pending')
        self.assertEqual(Translations(self.store).enrich([original])[0]['title_ru'], 'Законопроект принят')

    def test_batch_accepts_only_unique_requested_ids_and_retries_failed_after_hour(self):
        candidates = [{'title': title} for title in ('First', 'Second', 'Third', 'Fourth', 'OpenAI')]
        def respond(payload):
            ids = [entry['id'] for entry in payload['headlines']]
            return {'translations': [
                {'id': ids[0], 'title_ru': 'Первый'}, {'id': ids[0], 'title_ru': 'Дубликат'},
                {'id': 'unknown', 'title_ru': 'Чужой'}, {'id': ids[2], 'title_ru': '<b>Третий</b>'},
                {'id': ids[3], 'title_ru': 'Четвёртый'}, {'id': ids[4], 'title_ru': 'OpenAI'}]}
        with patch('studio.translations.time.time', return_value=100):
            rows = self.service.translate_headlines(Model(respond), candidates)
        self.assertEqual([r['translation_status'] for r in rows], ['failed', 'failed', 'failed', 'done', 'done'])
        self.assertEqual([r['title_display'] for r in rows], ['First', 'Second', 'Third', 'Четвёртый', 'OpenAI'])
        with patch('studio.translations.time.time', return_value=3699):
            self.assertEqual(self.service.needs_headlines(candidates), [])
        with patch('studio.translations.time.time', return_value=3700):
            self.assertEqual(len(self.service.needs_headlines(candidates)), 3)

    def test_foreign_sentences_echoed_by_model_remain_pending_for_retry(self):
        headline = {'title': 'Court publishes new rules'}
        model = Model(lambda req: {'translations': [
            {'id': entry['id'], 'title_ru': entry['title']} for entry in req['headlines']
        ]})
        row = self.service.translate_headlines(model, [headline])[0]
        self.assertEqual(row['translation_status'], 'failed')
        self.assertEqual(row['title_ru'], '')
        key = self.service.queue_article(self.url)['id']
        source = dict(headline, text='An ordinary sentence that needs translation.')
        echo = Model(lambda req: {'text_ru': req['text']})
        row = self.service.translate_article(echo, key, lambda url: source)
        self.assertEqual(row['status'], 'failed')
        self.assertEqual(row['text_original'], source['text'])
        self.assertEqual(row['translated_characters'], 0)

    def test_russian_feed_with_foreign_headlines_uses_the_language_of_the_text(self):
        items = [
            {'title': 'Court sets hearing date', 'source_language': 'ru'},
            {'title': 'Қазақстандағы жаңалықтар', 'source_language': 'ru'},
            {'title': 'OpenAI выпустила модель', 'source_language': 'ru'},
        ]
        self.assertEqual([c['title'] for c in self.service.needs_headlines(items)],
                         ['Court sets hearing date', 'Қазақстандағы жаңалықтар'])

    def test_source_cache_does_not_cross_explicit_kazakh_and_auto_russian(self):
        title, text = 'Астана', 'Астана туралы хабар'
        auto = self.service.queue_text('auto', title, text)
        native = self.service.translate_article(None, auto['id'])
        self.assertEqual((native['status'], native['text_ru']), ('done', text))
        kk = self.service.queue_text('kk', title, text, 'kk')
        translated = self.service.translate_article(
            Model(lambda _: {'title_ru': 'Астана', 'text_ru': 'Новости об Астане'}), kk['id'])
        self.assertEqual((translated['status'], translated['text_ru']), ('done', 'Новости об Астане'))

    def test_title_only_failure_retains_completed_body_and_explicit_retry_translates_only_title(self):
        source = {'title': 'A new date', 'text': 'Tuesday was chosen.'}
        key = self.service.queue_article(self.url)['id']
        model = Model(lambda req: {'text_ru': 'Выбрали вторник.'} if 'text' in req else {})
        failed = self.service.translate_article(model, key, lambda url: source)
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('заголов', failed['error'].lower())
        self.assertEqual((failed['text_ru'], failed['text_original']), ('Выбрали вторник.', source['text']))
        self.assertEqual(failed['translated_characters'], len(source['text']))
        self.service.queue_article(self.url)
        retry = Model(lambda req: {'translations': [
            {'id': req['headlines'][0]['id'], 'title_ru': 'Новая дата'}]})
        done = self.service.translate_article(retry, key, lambda url: source)
        self.assertEqual((done['status'], done['title_ru'], done['text_ru']), ('done', 'Новая дата', 'Выбрали вторник.'))
        self.assertEqual(len(retry.requests), 1)

    def test_batch_never_sends_more_than_forty_unique_titles(self):
        candidates = [{'title': f'Published decision {i}'} for i in range(43)]
        model = Model(lambda payload: {'translations': [
            {'id': entry['id'], 'title_ru': 'Опубликованное решение'} for entry in payload['headlines']
        ]})
        rows = self.service.translate_headlines(model, candidates, limit=100)
        self.assertEqual(sum(r['translation_status'] == 'done' for r in rows), 40)
        self.assertEqual(rows[-1]['translation_status'], 'pending')

    def test_article_keeps_original_and_ordered_bounded_excerpt_across_requests(self):
        body = ('The original paragraph, including punctuation. ' * 40 + '\n\n') * 30
        source = {'title': 'An original title', 'text': body, 'fetched_at': '2026-11-20'}
        job = self.service.queue_article(self.url)
        def respond(payload):
            saved = self.service.article(job['id'])
            self.assertEqual(saved['text_original'], body)
            self.assertEqual(saved['completed_parts'], len(model.requests) - 1)
            return {'text_ru': 'Часть ' + str(len(model.requests)), 'title_ru': 'Название'}
        model = Model(respond)
        progress = []
        result = self.service.translate_article(model, job['id'], lambda url: source, progress.append)
        self.assertEqual(result['status'], 'done', result['error'])
        self.assertEqual(result['title_original'], source['title'])
        self.assertEqual(result['title_ru'], 'Название')
        self.assertEqual(result['fetched_at'], source['fetched_at'])
        self.assertEqual(result['total_characters'], len(body))
        self.assertEqual(result['translated_characters'], 48000)
        self.assertTrue(result['is_excerpt'])
        self.assertEqual(''.join(req['text'] for req in model.requests), body[:48000])
        self.assertTrue(all(len(req['text']) <= 6000 for req in model.requests))
        self.assertTrue(model.requests[0]['text'].endswith('\n'))
        self.assertEqual(result['text_ru'].split('\n\n'), ['Часть ' + str(i+1) for i in range(len(model.requests))])
        self.assertTrue(progress)
        self.assertEqual(self.service.queue_article(self.url)['status'], 'done')
        self.assertEqual(self.service.article(job['id']), result)
        other = self.service.queue_article(self.url + '?ref=2')
        reuse = self.service.translate_article(None, other['id'], lambda url: source)
        self.assertEqual((reuse['status'], reuse['text_ru']), ('done', result['text_ru']))

    def test_russian_article_skips_model_and_changed_content_cannot_reuse_stale_translation(self):
        body = 'Встреча состоялась в среду. ' * 2200
        job = self.service.queue_article(self.url)
        source = {'title': 'Новая встреча', 'text': body}
        result = self.service.translate_article(None, job['id'], lambda url: source)
        self.assertEqual(result['status'], 'done')
        self.assertEqual((result['text_ru'], result['title_ru']), (body, 'Новая встреча'))
        self.assertFalse(result['is_excerpt'])
        self.assertEqual(result['translated_characters'], len(body))
        self.service.queue_article(self.url, force=True)
        changed = {'title': 'A new date', 'text': 'The meeting will take place on Tuesday.'}
        result = self.service.translate_article(Model(lambda _: {'text_ru': 'Встреча пройдёт во вторник.', 'title_ru': 'Новая дата'}),
                                                job['id'], lambda url: changed)
        self.assertEqual((result['status'], result['text_ru']), ('done', 'Встреча пройдёт во вторник.'))
        self.assertEqual(result['title_original'], 'A new date')

    def test_failure_keeps_partial_and_retry_resumes_only_matching_source(self):
        source = {'title': 'Headline', 'text': 'An English paragraph. ' * 500}
        def respond(_):
            if len(model.requests) == 1:
                return {'text_ru': 'Первая часть', 'title_ru': 'Заголовок'}
            raise ValueError('arbitrary raw provider data')
        model = Model(respond)
        job = self.service.queue_article(self.url)
        result = self.service.translate_article(model, job['id'], lambda url: source)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['text_original'], source['text'])
        self.assertEqual(result['completed_parts'], 1)
        self.assertEqual(result['text_ru'], 'Первая часть')
        self.assertNotIn('provider data', result['error'])
        self.service.queue_article(self.url)
        retry = Model(lambda _: {'text_ru': 'Последняя часть'})
        result = self.service.translate_article(retry, job['id'], lambda url: source)
        self.assertEqual((result['status'], result['text_ru']), ('done', 'Первая часть\n\nПоследняя часть'))
        self.assertEqual(len(retry.requests), 1)

    def test_material_snapshot_is_saved_before_model_and_never_calls_reader(self):
        title = ' A title '
        body = ' The author described the event.  '
        key = 'story:7:en'
        job = self.service.queue_text(key, title, body, 'en')
        self.assertEqual((job['status'], job['url']), ('queued', 'material:' + key))
        self.assertEqual((job['title_original'], job['text_original']), (title, body))
        self.assertEqual(job['total_characters'], len(body))
        self.assertEqual(self.service.queue_text(key, title, body)['id'], job['id'])
        self.assertNotEqual(self.service.queue_text(key, title, body + '!')['id'], job['id'])
        self.assertNotEqual(self.service.queue_text('story:8:en', title, body)['id'], job['id'])
        failed = self.service.fail_article(job['id'], 'Не удалось запустить локальную модель.')
        self.assertEqual((failed['status'], failed['error']), ('failed', 'Не удалось запустить локальную модель.'))
        self.assertEqual(failed['text_original'], body)
        self.service.queue_text(key, title, body, 'en')
        model = Model(lambda req: {'text_ru': 'Автор описал событие.', 'title_ru': 'Название'})
        def no_network(_):
            self.fail('A material snapshot must never be fetched')
        done = self.service.translate_article(model, job['id'], reader=no_network)
        self.assertEqual((done['status'], done['text_original'], done['text_ru']),
                         ('done', body, 'Автор описал событие.'))
        self.assertEqual(self.service.queue_text(key, title, body, 'en'), done)
        self.assertEqual(self.service.fail_article(job['id'], 'Устаревшая ошибка'), done)
        with self.assertRaises(ValueError):
            self.service.queue_article(job['url'])

    def test_kazakh_material_uses_saved_language_even_without_distinctive_letters(self):
        snapshot = self.service.queue_text('story:1:kk', 'Астана', 'Астана туралы хабар', 'kk')
        model = Model(lambda _: {'text_ru': 'Новости об Астане', 'title_ru': 'Астана'})
        row = self.service.translate_article(model, snapshot['id'])
        self.assertEqual((row['status'], row['text_ru']), ('done', 'Новости об Астане'))

    def test_one_worker_claims_queued_article_and_restart_releases_unfinished_jobs(self):
        job = self.service.queue_article(self.url)
        started, release = threading.Event(), threading.Event()
        def reader(url):
            started.set()
            release.wait(2)
            return {'text': 'Проверяем заголовки источника.', 'title': 'Новости'}
        worker = threading.Thread(target=self.service.translate_article, args=(None, job['id'], reader))
        worker.start()
        try:
            self.assertTrue(started.wait(1))
            self.assertEqual(self.service.queue_article(self.url)['status'], 'running')
            self.assertEqual(self.service.translate_article(None, job['id'], lambda _: self.fail())['status'], 'running')
        finally:
            release.set()
            worker.join(3)
        self.assertEqual(self.service.article(job['id'])['status'], 'done')
        another = self.service.queue_article(self.url + '/2')
        restarted = Translations(self.store)
        self.assertEqual(restarted.article(another['id'])['status'], 'failed')
        self.assertEqual(restarted.queue_article(another['url'])['status'], 'queued')
        with self.assertRaises(KeyError):
            restarted.article('missing')

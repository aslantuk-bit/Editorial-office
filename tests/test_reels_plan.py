import unittest
from datetime import datetime, timedelta

from studio.plan import TZ, parse_at
from tests import test_reels_service as base

EVERY_DAY = {str(d): ['09:30'] for d in range(7)}


def when(text):
    return datetime.fromisoformat(text).replace(tzinfo=TZ)


class ReelsPlanTests(unittest.TestCase):
    transport = base.ReelsServiceTests.transport
    silero = base.ReelsServiceTests.silero
    connect_voice = base.ReelsServiceTests.connect_voice
    fake_render = base.ReelsServiceTests.fake_render
    tearDown = base.ReelsServiceTests.tearDown
    wait = base.ReelsServiceTests.wait
    ready = base.ReelsDeliverTests.ready
    deliver = base.ReelsDeliverTests.deliver

    def setUp(self):
        base.ReelsDeliverTests.setUp(self)
        self.plan = self.app.plan
        self.store.set_setting('publish_slots', EVERY_DAY)
        self.pick = self.store.create_pick({'title': 'Пост', 'category': 'life', 'body': 'Т', 'origin_url': 'https://x.kz/p',
                                            'pick': {'run': 1}})['id']

    def planned_pick(self, at):
        self.store.set_pick_plan(self.pick, at)

    def test_suggest_before_planned_post(self):
        # пост в пятницу 10:00 (2026-12-18); сейчас вторник вечером -> ближайший будущий слот за 1-3 дня: среда 09:30
        self.planned_pick('2026-12-18T10:00')
        self.assertEqual(self.plan.suggest_reel_slot(datetime(2026, 12, 18).date(), when('2026-12-15T20:00')),
                         '2026-12-16T09:30')
        # сейчас четверг утром, среда прошла -> четверг 09:30 уже прошёл? тогда остаётся ничего в окне -> слот следующего дня
        self.assertEqual(self.plan.suggest_reel_slot(datetime(2026, 12, 18).date(), when('2026-12-17T08:00')),
                         '2026-12-17T09:30')
        self.assertEqual(self.plan.suggest_reel_slot(datetime(2026, 12, 18).date(), when('2026-12-17T12:00')),
                         '2026-12-19T09:30')   # окно кончилось: слот следующего дня, но не день поста

    def test_suggest_skips_taken_slot(self):
        self.planned_pick('2026-12-18T10:00')
        self.planned_pick('2026-12-16T09:30')
        other = self.store.create_pick({'title': 'Д', 'category': 'life', 'body': 'Т', 'origin_url': 'https://x.kz/q',
                                        'pick': {'run': 1}})['id']
        self.assertEqual(self.plan.suggest_reel_slot(datetime(2026, 12, 18).date(), when('2026-12-15T20:00')),
                         '2026-12-17T09:30')
        self.assertTrue(other)

    def test_suggest_next_day_when_post_published(self):
        self.assertEqual(self.plan.suggest_reel_slot(None, when('2026-12-15T20:00')), '2026-12-16T09:30')
        self.assertEqual(self.plan.suggest_reel_slot(None, when('2026-12-15T07:00')), '2026-12-16T09:30')

    def test_suggest_stored_after_neural_build_not_planned(self):
        self.connect_voice()
        self.ready(self.pick, 'pick', voice='draft')
        self.app.reels.start_render('pick', self.pick, 'neural')
        self.wait()
        reel = self.app.reels.store.get('pick', self.pick)
        self.assertEqual(reel['status'], 'final')
        self.assertRegex(reel['suggest_at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d$')
        self.assertIsNone(reel['plan_at'])

    def test_same_day_warning_and_confirm(self):
        self.planned_pick('2026-12-30T10:00')
        self.ready(self.pick, 'pick')
        r = self.app.reels
        got = r.plan('pick', self.pick, '2026-12-30T09:30')
        self.assertTrue(got['conflict'])
        self.assertRegex(got['suggest'], r'^\d{4}-')
        self.assertIsNone(r.store.get('pick', self.pick)['plan_at'])
        v = r.plan('pick', self.pick, '2026-12-30T09:30', confirm_same_day=True)
        self.assertEqual((v['status'], v['plan_at'], v['same_day_confirmed']), ('planned', '2026-12-30T09:30', '2026-12-30'))
        free = r.plan('pick', self.pick, '2026-12-29T09:30')
        self.assertEqual((free['status'], free['plan_at'], free['same_day_confirmed']), ('planned', '2026-12-29T09:30', None))
        off = r.plan('pick', self.pick, None)
        self.assertEqual((off['status'], off['plan_at']), ('final', None))

    def test_view_marks_post_today_for_manual_publish(self):
        self.ready(self.pick, 'pick')
        self.assertFalse(self.app.reels.view('pick', self.pick)['post_today'])
        today = datetime.now(TZ).strftime('%Y-%m-%d')
        self.planned_pick(today + 'T23:00')
        self.assertTrue(self.app.reels.view('pick', self.pick)['post_today'])
        self.planned_pick((datetime.now(TZ) + timedelta(days=4)).strftime('%Y-%m-%dT10:00'))
        self.assertFalse(self.app.reels.view('pick', self.pick)['post_today'])

    def test_post_planned_onto_reel_day_warns(self):
        self.ready(self.pick, 'pick')
        day = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%d')
        self.app.reels.plan('pick', self.pick, day + 'T09:30')
        got = self.plan.schedule(self.pick, day + 'T18:00')
        self.assertEqual(got['reel_same_day']['at'], day + 'T09:30')
        self.assertRegex(got['reel_same_day']['suggest'], r'^\d{4}-')
        self.assertEqual(self.store.get(self.pick)['pick']['plan_at'], day + 'T18:00')   # пост всё равно в плане
        other = (datetime.now(TZ) + timedelta(days=5)).strftime('%Y-%m-%dT18:00')
        self.assertNotIn('reel_same_day', self.plan.schedule(self.pick, other))

    def test_facebook_only_has_no_same_day_rule(self):
        self.planned_pick('2026-12-30T10:00')
        self.ready(self.pick, 'pick')
        r = self.app.reels
        self.assertEqual(r.plan('pick', self.pick, '2026-12-30T09:30', platforms=['facebook'])['status'], 'planned')

    def test_plan_refuses_draft_and_stale(self):
        self.ready(self.pick, 'pick', voice='draft')
        with self.assertRaisesRegex(ValueError, 'Сначала озвучьте ролик чисто'):
            self.app.reels.plan('pick', self.pick, '2026-12-30T09:30')

    def test_personal_published_delivery_counts_as_same_day(self):
        self.ready()
        day = datetime.now(TZ) + timedelta(days=2)
        at = day.strftime('%Y-%m-%dT09:30')
        self.assertFalse(self.plan.reel_conflict('personal', self.pid, at))
        today = datetime.now(TZ).strftime('%Y-%m-%dT09:30')
        self.app.personal.set_delivery(self.pid, 'telegram', {'status': 'published'})
        self.app.personal.set_delivery(self.pid, 'facebook', {'status': 'published'})
        self.assertFalse(self.plan.reel_conflict('personal', self.pid, today))        # не Instagram: день не занят
        self.app.personal.set_delivery(self.pid, 'instagram', {'status': 'published'})
        self.assertTrue(self.plan.reel_conflict('personal', self.pid, today))
        self.assertFalse(self.plan.reel_conflict('personal', self.pid, at))

    def test_personal_marked_published_is_not_instagram_day(self):
        self.ready()
        post = self.app.personal.get(self.pid)
        self.app.personal.mark_published(self.pid, post['revision'])
        today = datetime.now(TZ).strftime('%Y-%m-%dT09:30')
        self.assertFalse(self.plan.reel_conflict('personal', self.pid, today))

    def test_suggest_without_template_respects_post_day_and_taken(self):
        self.store.set_setting('publish_slots', {})
        now = when('2026-12-15T20:00')
        self.assertEqual(self.plan.suggest_reel_slot(None, now), '2026-12-16T10:00')
        self.assertEqual(self.plan.suggest_reel_slot(datetime(2026, 12, 16).date(), now), '2026-12-17T10:00')
        self.planned_pick('2026-12-16T10:00')
        self.assertEqual(self.plan.suggest_reel_slot(None, now), '2026-12-17T10:00')

    def test_post_warning_only_for_instagram_and_not_after_confirmation(self):
        self.ready(self.pick, 'pick')
        day = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%d')
        r = self.app.reels
        r.plan('pick', self.pick, day + 'T09:30', platforms=['facebook'])
        self.assertNotIn('reel_same_day', self.plan.schedule(self.pick, day + 'T18:00'))
        r.plan('pick', self.pick, day + 'T09:30', platforms=['instagram'], confirm_same_day=True)
        self.assertNotIn('reel_same_day', self.plan.schedule(self.pick, day + 'T19:00'))   # день подтверждён автором

    def test_reel_item_conflict_follows_confirmation(self):
        self.planned_pick('2026-12-30T10:00')
        self.ready(self.pick, 'pick')
        r = self.app.reels
        r.plan('pick', self.pick, '2026-12-30T09:30', confirm_same_day=True)
        item = [i for i in self.plan.reel_items() if i['id'] == self.pick][0]
        self.assertFalse(item['conflict'])
        self.assertTrue(self.plan.reel_conflict('pick', self.pick, '2026-12-30T09:30'))
        r.store.change('pick', self.pick, None, lambda x: x.update(same_day_confirmed=None))
        self.assertTrue([i for i in self.plan.reel_items() if i['id'] == self.pick][0]['conflict'])

    def test_planned_reel_with_caption_errors_is_unplanned_not_sent(self):
        self.ready(self.pick, 'pick')
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r.plan('pick', self.pick, at)
        reel = r.store.get('pick', self.pick)
        r.edit('pick', self.pick, reel['revision'], {**self.script, 'caption': 'Иначе 99%\nПодробно — в посте в профиле'})
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        got = r.store.get('pick', self.pick)
        self.assertEqual((got['status'], got['plan_at'], got['error']), ('script', None, 'Исправьте ошибки в сценарии'))
        self.assertEqual(self.client.calls, [])

    def test_due_reel_sent_at_its_time(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.app.reels.plan('pick', self.pick, at)
        self.plan.publish_due(parse_at(at) - timedelta(minutes=1))
        self.assertEqual(self.client.calls, [])
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        reel = self.app.reels.store.get('pick', self.pick)
        self.assertEqual(reel['status'], 'published')
        self.assertEqual({c[1] for c in self.client.calls if c[0] == 'reel'}, {'instagram', 'facebook'})
        n = len(self.client.calls)
        self.plan.publish_due(parse_at(at) + timedelta(minutes=2))
        self.wait()
        self.assertEqual(len(self.client.calls), n)

    def test_due_uses_remembered_platforms(self):
        self.ready(self.pick, 'pick')
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        v = r.plan('pick', self.pick, at, platforms=['telegram', 'instagram'])
        self.assertEqual(v['platforms'], ['telegram', 'instagram'])
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        self.assertEqual({c[1] for c in self.client.calls if c[0] == 'reel'}, {'telegram', 'instagram'})

    def test_plan_default_platforms_are_connected_ig_fb(self):
        self.ready(self.pick, 'pick')
        self.accounts = [a for a in self.accounts if a['platform'] != 'facebook']
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.assertEqual(r.plan('pick', self.pick, at)['platforms'], ['instagram'])
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        reel = r.store.get('pick', self.pick)
        self.assertEqual(reel['status'], 'published')
        self.assertEqual({c[1] for c in self.client.calls if c[0] == 'reel'}, {'instagram'})

    def test_plan_route_takes_platforms_and_validates(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        base = f'/api/reels/pick/{self.pick}/plan'
        status, v = self.app.dispatch('POST', base, {'at': at, 'platforms': ['telegram']})
        self.assertEqual((status, v['platforms']), (200, ['telegram']))
        self.accounts = [a for a in self.accounts if a['platform'] != 'telegram']
        for bad in (['telegram'], ['vk'], [], 'instagram'):
            self.assertEqual(self.app.dispatch('POST', base, {'at': at, 'platforms': bad})[0], 422, bad)
        self.assertEqual(self.app.reels.store.get('pick', self.pick)['platforms'], ['telegram'])

    def test_due_reel_held_when_post_moved_to_same_day(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.app.reels.plan('pick', self.pick, at)
        self.planned_pick(at[:10] + 'T18:00')          # пост сдвинули на тот же день
        v = self.app.reels.view('pick', self.pick)
        self.assertTrue(v['same_day'])
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        reel = self.app.reels.store.get('pick', self.pick)
        self.assertEqual(reel['status'], 'waiting_date')
        self.assertRegex(reel['suggest_at'], r'^\d{4}-')
        self.assertNotEqual(reel['suggest_at'][:10], at[:10])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(reel['plan_at'], at)           # сам не переносится

    def test_confirmed_same_day_goes_out(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.planned_pick(at[:10] + 'T18:00')
        self.app.reels.plan('pick', self.pick, at, confirm_same_day=True)
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        self.assertEqual(self.app.reels.store.get('pick', self.pick)['status'], 'published')

    def test_orphan_reel_skipped(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.app.reels.plan('pick', self.pick, at)
        self.store.archive(self.pick, self.store.get(self.pick)['revision'], True)
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        reel = self.app.reels.store.get('pick', self.pick)
        self.assertEqual((reel['status'], reel['error']), ('planned', None))
        self.assertEqual(self.client.calls, [])

    def test_stale_draft_late_never_sent(self):
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        self.ready(self.pick, 'pick')
        r.plan('pick', self.pick, at)
        reel = r.store.get('pick', self.pick)
        r.edit('pick', self.pick, reel['revision'], base.new_scenes(self.script))
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        got = r.store.get('pick', self.pick)
        self.assertEqual((got['status'], got['error']), ('failed', 'Сценарий изменён — пересоберите ролик'))
        # опоздание
        r.store.change('pick', self.pick, None, lambda x: x.update(status='planned', error=None))
        r.store.set_script('pick', self.pick, None, reel['script'])
        r.store.set_built('pick', self.pick, {**r.store.get('pick', self.pick)['built'], 'script_revision': r.store.get('pick', self.pick)['revision']})
        self.plan.publish_due(parse_at(at) + timedelta(hours=13))
        got = r.store.get('pick', self.pick)
        self.assertEqual((got['status'], got['error']), ('failed', 'Время публикации прошло'))
        # черновой голос
        r.store.change('pick', self.pick, None, lambda x: x.update(status='planned', error=None))
        r.store.set_built('pick', self.pick, {**got['built'], 'voice': 'draft', 'voice_sig': None})
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.assertEqual(r.store.get('pick', self.pick)['error'], 'Сначала озвучьте ролик чисто')
        self.assertEqual(self.client.calls, [])

    def test_running_job_retried_next_tick(self):
        self.ready(self.pick, 'pick')
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r = self.app.reels
        r.plan('pick', self.pick, at)
        self.app.store.reserve_job('reel:' + self.pick, {'id': 'x1', 'material_id': 'reel:' + self.pick, 'task': 'reel_render',
                                                         'status': 'running', 'message': '', 'created_at': '2026-01-01', 'error': None})
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.assertEqual(r.store.get('pick', self.pick)['status'], 'planned')
        self.assertEqual(self.client.calls, [])

    def test_render_on_planned_reel_stays_planned(self):
        self.ready(self.pick, 'pick')
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r.plan('pick', self.pick, at)
        reel = r.store.get('pick', self.pick)
        new = {**reel['script'], 'caption': 'Иначе'}
        out = r.edit('pick', self.pick, reel['revision'], new)       # «Сохранить и собрать»: правка...
        self.assertEqual(out['status'], 'planned')
        r.store.change('pick', self.pick, None, lambda x: x.update(check=[]))   # (короткий учебный сценарий не проходит проверку длины)
        r.start_render('pick', self.pick, 'draft')                   # ...и сборка
        self.wait()
        got = r.store.get('pick', self.pick)
        self.assertEqual((got['status'], got['plan_at']), ('planned', at))
        self.assertFalse(r.view('pick', self.pick)['stale'])
        items = [i for d in self.plan.view(at[:10])['days'] for i in d['items'] if i.get('kind') == 'reel']
        self.assertEqual([(i['id'], i['state']) for i in items], [(self.pick, 'planned')])
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))     # черновой голос по плану не уходит
        self.assertEqual(r.store.get('pick', self.pick)['error'], 'Сначала озвучьте ролик чисто')
        self.assertEqual(self.client.calls, [])

    def test_unplan_restores_suggestion(self):
        self.ready(self.pick, 'pick')
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r.plan('pick', self.pick, at)
        self.assertIsNone(r.store.get('pick', self.pick)['suggest_at'])
        off = r.plan('pick', self.pick, None)
        self.assertRegex(off['suggest_at'] or '', r'^\d{4}-\d\d-\d\dT\d\d:\d\d$')
        self.assertGreater(parse_at(off['suggest_at']), datetime.now(TZ))

    def test_view_refreshes_missing_or_past_suggestion(self):
        self.ready(self.pick, 'pick')
        r = self.app.reels
        r.store.change('pick', self.pick, None, lambda x: x.update(suggest_at='2020-01-01T09:30'))
        v = r.view('pick', self.pick)
        self.assertGreater(parse_at(v['suggest_at']), datetime.now(TZ))
        self.assertEqual(r.store.get('pick', self.pick)['suggest_at'], v['suggest_at'])
        # «Время публикации прошло»: ролик не вышел, но дату можно выбрать снова
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r.plan('pick', self.pick, at)
        self.plan.publish_due(parse_at(at) + timedelta(hours=13))
        v = r.view('pick', self.pick)
        self.assertEqual((v['status'], v['error']), ('failed', 'Время публикации прошло'))
        self.assertTrue(v['can_publish'])
        self.assertGreater(parse_at(v['suggest_at']), datetime.now(TZ))
        draft = self.store.create_pick({'title': 'Ч', 'category': 'life', 'body': 'Т', 'origin_url': 'https://x.kz/d',
                                        'pick': {'run': 1}})['id']
        self.ready(draft, 'pick', voice='draft')
        self.assertIsNone(r.view('pick', draft).get('suggest_at'))      # черновой голос: даты не предлагаем

    def test_all_platforms_failed_keeps_platform_error(self):
        from studio.delivery import DeliveryRejected
        self.ready(self.pick, 'pick')
        r = self.app.reels
        at = (datetime.now(TZ) + timedelta(days=3)).strftime('%Y-%m-%dT09:30')
        r.plan('pick', self.pick, at)
        self.client.fail[('reel', 'instagram')] = DeliveryRejected('Instagram отклонил видео')
        self.client.fail[('reel', 'facebook')] = DeliveryRejected('Страница отклонила ролик')
        self.plan.publish_due(parse_at(at) + timedelta(minutes=1))
        self.wait()
        self.plan.publish_due(parse_at(at) + timedelta(minutes=2))
        got = r.store.get('pick', self.pick)
        self.assertEqual(got['status'], 'failed')
        self.assertEqual(got['error'], 'Instagram: Instagram отклонил видео')

    def test_post_planned_onto_day_reel_went_out_warns(self):
        from datetime import timezone
        self.ready(self.pick, 'pick')
        reel = self.deliver(['instagram', 'facebook'], self.pick, 'pick')
        self.assertRegex(reel['deliveries']['instagram']['at'], r'^\d{4}-\d\d-\d\dT')
        later = datetime.now(TZ) + timedelta(days=2)
        stamp = later.replace(hour=9, minute=30).astimezone(timezone.utc).isoformat()
        self.app.reels.store.change('pick', self.pick, None,
                                    lambda r: r['deliveries']['instagram'].update(at=stamp))
        got = self.plan.schedule(self.pick, later.strftime('%Y-%m-%dT18:00'))
        self.assertTrue(got['reel_same_day']['published'])
        self.assertEqual(got['reel_same_day']['at'], later.strftime('%Y-%m-%dT09:30'))
        other = (later + timedelta(days=1)).strftime('%Y-%m-%dT18:00')
        self.assertNotIn('reel_same_day', self.plan.schedule(self.pick, other))
        # вышел только на Facebook — правило Instagram не действует
        self.app.reels.store.change('pick', self.pick, None,
                                    lambda r: r['deliveries'].update(facebook={**r['deliveries']['instagram'], 'post_id': 'f'},
                                                                     instagram={'status': 'failed', 'error': 'x'}))
        self.assertNotIn('reel_same_day', self.plan.schedule(self.pick, later.strftime('%Y-%m-%dT18:00')))

    def test_view_lists_reels_and_counts_slots(self):
        self.ready(self.pick, 'pick')
        day = datetime.now(TZ).date() + timedelta(days=1)
        at = f'{day.isoformat()}T09:30'
        before = self.plan.view(day.isoformat())
        free_before = before['stats']['free_slots']
        self.app.reels.plan('pick', self.pick, at)
        v = self.plan.view(day.isoformat())
        items = [i for d in v['days'] for i in d['items'] if i.get('kind') == 'reel']
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it['owner_kind'], it['id'], it['title'], it['state'], it['at']), ('pick', self.pick, 'Пост', 'planned', at))
        self.assertEqual(v['stats']['free_slots'], free_before - 1)
        self.assertEqual(v['stats']['planned'], 0)


if __name__ == '__main__':
    unittest.main()

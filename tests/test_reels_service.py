import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path

from studio.delivery import DeliveryRejected
from studio.reels.store import ReelStore
from studio.store import Conflict, Store

def new_scenes(script):
    """Тот же сценарий с изменённой сценой: видео от него устаревает (в отличие от одной подписи)."""
    scenes = [dict(sc) for sc in script['scenes']]
    scenes[1]['voice'] = scenes[1]['voice'] + ' ещё'
    return {**script, 'scenes': scenes}


SCRIPT = {'scenes': [{'type': 'hook', 'screen': 'a', 'voice': 'Раз', 'params': {}},
                     {'type': 'quote', 'screen': 'b', 'voice': 'Два', 'params': {}},
                     {'type': 'quote', 'screen': 'c', 'voice': 'Три', 'params': {}},
                     {'type': 'outro', 'screen': 'в посте', 'voice': 'Подробный разбор — в посте', 'params': {}}],
          'caption': 'Подробно — в посте в профиле', 'checked': True}


class FakeVoice:
    texts = []      # что озвучено (общий список на тест; очищается в setUp)

    def synth(self, text, out):
        FakeVoice.texts.append(text)
        Path(out).write_bytes(b'RIFF')
        return 1.0


class FakeSecrets:
    def __init__(self):
        self.values = {}

    def set(self, k, v):
        self.values[k] = v

    def get(self, k):
        return self.values.get(k)

    def delete(self, k):
        self.values.pop(k, None)


KEY = 'sk-test-SECRET-1234567890'
FFMPEG = '/opt/homebrew/bin/ffmpeg'
HAVE_FFMPEG = Path(FFMPEG).exists()


def make_mp3():
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'a.mp3'
        subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.5',
                        '-c:a', 'libmp3lame', str(out)], check=True)
        return out.read_bytes()


def make_wav():
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b'\x00\x00' * 12000)
    return buf.getvalue()


VOICES = {'voices': [
    {'voice_id': 'en1', 'name': 'English', 'labels': {'language': 'en'}},
    {'voice_id': 'ru1', 'name': 'Руслан', 'labels': {'language': 'ru'}},
    {'voice_id': 'ru2', 'name': 'Ира', 'labels': {'accent': 'Russian'}},
    {'voice_id': 'ml1', 'name': 'Multi', 'labels': {'description': 'multilingual'}},
    {'voice_id': 'ml2', 'name': 'Multi2', 'verified_languages': [{'language': 'en'}, {'language': 'de'}]},
    {'voice_id': 'ml3', 'name': 'Multi3', 'labels': {'language': 'multilingual'}}]}


class ReelsServiceTests(unittest.TestCase):
    def setUp(self):
        from studio.server import Application
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data' / 'db')
        self.app = Application(self.store)
        self.app.model_pair = lambda *a, **k: (_ for _ in ()).throw(ValueError('нет модели'))
        self.app.reel_models = lambda *a, **k: ['m']
        r = self.app.reels
        self.seen = []
        self.gate = None
        r.write_script = lambda post, models, **k: (self.seen.append(post), dict(SCRIPT))[1]
        r.draft_voice = FakeVoice
        FakeVoice.texts = []
        r.secrets = self.secrets = FakeSecrets()
        self.calls = []
        self.fail_at = None
        r.voice_transport = self.transport
        self.silero_calls = []
        self.silero_down = False
        r.silero_transport = self.silero
        self.apple_installed = [{'id': 'yuri_enhanced', 'name': 'Yuri (Enhanced)'}]
        r.apple_list = lambda: self.apple_installed
        self.apple_made = []

        def apple_voice(name):
            from studio.reels.voice import AppleVoice
            v = AppleVoice(name)
            real = v.synth

            def synth(text, out):
                self.apple_made.append((name, v.speed, text))
                Path(out).write_bytes(make_wav())
                from studio.reels.voice import _to_wav, duration
                tmp = Path(out).with_suffix('.tmp.wav')
                tmp.write_bytes(make_wav())
                _to_wav(tmp, Path(out), v.speed)
                tmp.unlink()
                return duration(Path(out))
            v.synth = synth
            return v
        r.apple_voice = apple_voice
        r.render = self.fake_render
        self.mp3 = make_mp3() if HAVE_FFMPEG else b''
        self.pid = self.app.personal.create('Текст поста', 'Заголовок')['id']

    def transport(self, method, path, headers, body):
        self.calls.append((method, path, dict(headers), body))
        if path.startswith('/v1/voices'):
            return 200, json.dumps(VOICES).encode()
        n = sum(1 for c in self.calls if c[0] == 'POST')
        if self.fail_at and n >= self.fail_at:
            return 429, ('rate limit ' + KEY).encode()
        return 200, self.mp3

    def silero(self, method, path, body=None, timeout=60):
        self.silero_calls.append((method, path, body, timeout))
        if self.silero_down:
            raise ValueError('нет службы')
        if path == '/health':
            return 200, json.dumps({'ok': True, 'voice': 'eugene', 'voices': ['aidar', 'baya', 'eugene', 'kseniya', 'xenia']}).encode()
        return 200, make_wav()

    def connect_voice(self):
        self.secrets.set('reels-elevenlabs', KEY)
        self.store.set_setting('reels_voice', {'engine': 'elevenlabs', 'voice_id': 'ru1', 'name': 'Руслан'})

    def fake_render(self, script, wavs, durations, style, folder, name):
        self.seen_status = [r['status'] for r in self.app.reels.store.all()][-1]
        if self.gate:
            self.gate[0].set()
            self.gate[1].wait(5)
        (Path(folder) / f'{name}.mp4').write_bytes(bytes(range(100)))
        (Path(folder) / f'{name}-poster.jpg').write_bytes(b'jpg')
        return {'video': f'{name}.mp4', 'poster': f'{name}-poster.jpg', 'duration': 4.0}

    def tearDown(self):
        self.app.executor.shutdown(wait=True)
        self.app.pick_executor.shutdown(wait=True)
        self.app.reel_executor.shutdown(wait=True)
        self.app.investigate_executor.shutdown(wait=True)
        self.tmp.cleanup()

    def wait(self):
        self.app.reel_executor.submit(lambda: None).result(10)

    def test_make_runs_script_then_draft_render(self):
        job = self.app.reels.start_make('personal', self.pid)
        self.assertEqual(job['task'], 'reel_script')
        self.wait()
        reel = self.app.reels.view('personal', self.pid)
        self.assertEqual(self.seen_status, 'rendering')
        self.assertEqual(reel['status'], 'draft')
        self.assertEqual(reel['built']['voice'], 'draft')
        self.assertEqual(reel['built']['script_revision'], reel['revision'])
        self.assertFalse(reel['stale'])
        self.assertEqual(len(reel['built']['durations']), len(SCRIPT['scenes']))
        self.assertTrue(all(isinstance(d, (int, float)) and d > 0 for d in reel['built']['durations']))
        self.assertTrue(reel['video_url'].endswith(f'/video?v={reel["revision"]}'))
        self.assertEqual(self.store.job(job['id'])['status'], 'done')
        self.assertEqual(self.seen[0]['title'], 'Заголовок')

    def test_each_render_gets_its_own_build_stamp(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        first = self.app.reels.view('personal', self.pid)['built']['at']
        self.app.reels.start_render('personal', self.pid, 'draft')
        self.wait()
        second = self.app.reels.view('personal', self.pid)['built']
        self.assertTrue(first and second['at'])
        self.assertNotEqual(first, second['at'])

    def test_reel_job_does_not_block_post_job(self):
        self.app.store.reserve_job('reel:' + self.pid, dict(id='j1', material_id='reel:' + self.pid, task='reel_script', status='running'))
        with self.assertRaises(Conflict):
            self.app.reels.start_make('personal', self.pid)
        self.assertIsNone(self.app.store.active_job(self.pid))
        with self.assertRaisesRegex(ValueError, 'нет модели'):
            self.app.start_personal_translation(self.pid)   # дошла до модели, а не упёрлась в задание ролика

    def test_reel_job_does_not_hold_post_executor(self):
        self.gate = (threading.Event(), threading.Event())
        self.app.reels.start_make('personal', self.pid)
        self.assertTrue(self.gate[0].wait(5))           # ролик собирается и держит своё задание
        try:
            self.assertEqual(self.app.pick_executor.submit(lambda: 'пост').result(2), 'пост')
        finally:
            self.gate[1].set()
        self.wait()

    def test_scene_edit_after_build_marks_stale(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        reel = self.app.reels.view('personal', self.pid)
        new = {**SCRIPT, 'scenes': [dict(SCRIPT['scenes'][0], voice='Иначе')] + SCRIPT['scenes'][1:]}
        edited = self.app.reels.edit('personal', self.pid, reel['revision'], new)
        self.assertEqual(edited['status'], 'script')
        self.assertTrue(edited['stale'])

    def test_look_defaults_to_static_and_is_passed_to_render(self):
        styles = []
        real = self.app.reels.render
        self.app.reels.render = lambda script, wavs, durs, style, folder, name: (styles.append(style.get('look')), real(script, wavs, durs, style, folder, name))[1]
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['look'], v['built']['look'], styles), ('static', 'static', ['static']))

    def test_look_change_marks_built_video_stale_and_next_build_uses_it(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.set_look('personal', self.pid, 'cartoon')
        self.assertEqual((v['look'], v['stale']), ('cartoon', True))
        self.assertEqual(self.app.reels.default_look(), 'cartoon')      # запоминается для новых роликов
        v = self.app.reels.set_look('personal', self.pid, 'static')
        self.assertFalse(v['stale'])                                    # вернули прежнее — пересборка не нужна
        self.app.reels.set_look('personal', self.pid, 'kinetic')
        self.app.reels.start_render('personal', self.pid, 'draft')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['built']['look'], v['stale']), ('kinetic', False))

    def test_old_record_without_look_is_static(self):
        built = {'script_revision': 1}
        self.assertFalse(ReelStore.stale({'built': built, 'revision': 1}))
        self.assertTrue(ReelStore.stale({'built': built, 'revision': 1, 'look': 'cartoon'}))
        self.assertFalse(ReelStore.stale({'built': {**built, 'look': 'static'}, 'revision': 1, 'look': None}))

    def test_look_route_validates_and_is_guarded(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        status, body = self.app.reels.route('POST', ['api', 'reels', 'personal', self.pid, 'look'], {'look': 'kinetic'})
        self.assertEqual((status, body['look']), (200, 'kinetic'))
        for bad in ('neon', None, '', 5):
            with self.assertRaises(ValueError):
                self.app.reels.route('POST', ['api', 'reels', 'personal', self.pid, 'look'], {'look': bad})
        self.assertEqual(self.app.reels.view('personal', self.pid)['look'], 'kinetic')
        self.app.reels.store.set_status('personal', self.pid, 'published')
        with self.assertRaises(ValueError):
            self.app.reels.set_look('personal', self.pid, 'cartoon')
        self.app.reels.store.set_status('personal', self.pid, 'draft')
        self.app.store.reserve_job('reel:' + self.pid, dict(id='jl', material_id='reel:' + self.pid, task='reel_render', status='running'))
        with self.assertRaises(Conflict):
            self.app.reels.set_look('personal', self.pid, 'cartoon')

    def test_new_reel_takes_last_chosen_look(self):
        self.app.store.set_setting('reels_look', 'cartoon')
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        self.assertEqual(self.app.reels.view('personal', self.pid)['look'], 'cartoon')

    def test_edit_refused_while_job_active(self):
        self.gate = (threading.Event(), threading.Event())
        self.app.reels.start_make('personal', self.pid)
        self.assertTrue(self.gate[0].wait(5))
        rev = self.app.reels.view('personal', self.pid)['revision']
        with self.assertRaisesRegex(Conflict, 'Дождитесь окончания'):
            self.app.reels.edit('personal', self.pid, rev, dict(SCRIPT))
        self.gate[1].set()
        self.wait()

    def test_edit_status_rules(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        st = self.app.reels.store
        rev = st.get('personal', self.pid)['revision']
        new = {**SCRIPT, 'caption': SCRIPT['caption'] + ' '}
        st.set_status('personal', self.pid, 'planned')
        out = self.app.reels.edit('personal', self.pid, rev, new)
        self.assertEqual((out['status'], out['stale']), ('planned', False))      # одна подпись: пересборка не нужна
        out = self.app.reels.edit('personal', self.pid, out['revision'], new_scenes(SCRIPT))
        self.assertEqual((out['status'], out['stale']), ('planned', True))
        st.set_status('personal', self.pid, 'published')
        with self.assertRaisesRegex(ValueError, 'уже опубликован'):
            self.app.reels.edit('personal', self.pid, out['revision'], new)
        st.set_status('personal', self.pid, 'failed', 'x')
        st.set_status('personal', self.pid, 'draft')
        self.assertEqual(self.app.reels.edit('personal', self.pid, out['revision'], new)['status'], 'script')

    def test_edit_requires_revision(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        for rev in (None, '1'):
            with self.assertRaisesRegex(ValueError, 'нет версии'):
                self.app.reels.edit('personal', self.pid, rev, dict(SCRIPT))
        self.assertEqual(self.app.dispatch('POST', f'/api/reels/personal/{self.pid}/script', {'script': SCRIPT})[0], 422)

    def test_corrupt_reel_row_does_not_break_lists(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        with self.store.connect() as con:
            con.execute("UPDATE reels SET data='{broken'")
        status, personal = self.app.dispatch('GET', '/api/personal', {})
        self.assertEqual(status, 200)
        self.assertEqual(personal['drafts'][0]['reel']['error'], 'Ролик не читается')
        self.assertIs(personal['drafts'][0]['reel']['has_script'], False)
        status, picks = self.app.dispatch('GET', '/api/picks', {})
        self.assertEqual(status, 200)

    def test_list_view_omits_script(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        reel = self.app.dispatch('GET', '/api/personal', {})[1]['drafts'][0]['reel']
        self.assertNotIn('script', reel)
        self.assertEqual((reel['status'], reel['check_count']), ('draft', 0))
        self.assertIs(reel['has_script'], True)
        self.assertIn('script', self.app.dispatch('GET', f'/api/reels/personal/{self.pid}', {})[1])

    def test_edit_returns_check_errors_without_raising(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        rev = self.app.reels.view('personal', self.pid)['revision']
        bad = {**SCRIPT, 'caption': 'без строки'}
        out = self.app.reels.edit('personal', self.pid, rev, bad)
        self.assertTrue(out['check'])
        self.assertFalse(out['script']['checked'])
        with self.assertRaises(ValueError):
            self.app.reels.start_render('personal', self.pid, 'draft')
        with self.assertRaises(Conflict):
            self.app.reels.edit('personal', self.pid, rev, bad)

    def test_script_failure_sets_failed_with_text(self):
        def boom(post, models, **k):
            raise ValueError('Сценарий не прошёл проверку: цифра 7')
        self.app.reels.write_script = boom
        job = self.app.reels.start_make('personal', self.pid)
        self.wait()
        reel = self.app.reels.view('personal', self.pid)
        self.assertEqual(reel['status'], 'failed')
        self.assertEqual(reel['error'], 'Сценарий не прошёл проверку: цифра 7')
        self.assertEqual(self.store.job(job['id'])['error'], reel['error'])
        self.assertIsNone(reel['busy'])

    def test_script_failing_check_is_kept_for_author(self):
        bad = json.loads(json.dumps(SCRIPT))
        bad['scenes'][1]['screen'] = 'Штраф 999 МРП'
        bad['checked'] = False
        self.app.reels.write_script = lambda post, models, **k: json.loads(json.dumps(bad))
        rendered = []
        self.app.reels.render = lambda *a, **k: rendered.append(a)
        job = self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['status'], v['built'], v['error']), ('script', None, None))
        self.assertEqual(v['script']['scenes'][1]['screen'], 'Штраф 999 МРП')
        self.assertIn({'scene': 1, 'error': 'Числа нет в посте: 999МРП'}, v['check'])
        self.assertEqual(rendered, [])
        self.assertEqual(self.store.job(job['id'])['status'], 'done')
        listed = self.app.dispatch('GET', '/api/personal', {})[1]['drafts'][0]['reel']
        self.assertEqual(listed['status'], 'script')
        self.assertGreater(listed['check_count'], 0)
        with self.assertRaisesRegex(ValueError, 'Исправьте ошибки'):
            self.app.reels.start_render('personal', self.pid, 'draft')

    def test_neural_not_yet(self):
        self.store.set_setting('reels_voice', {'engine': 'elevenlabs'})
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        with self.assertRaisesRegex(ValueError, 'Подключите голос'):
            self.app.reels.start_render('personal', self.pid, 'neural')

    def make_draft(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        return self.app.reels.view('personal', self.pid)

    def test_neural_requires_key_and_voice(self):
        self.make_draft()
        self.store.set_setting('reels_voice', {'engine': 'elevenlabs'})
        self.secrets.set('reels-elevenlabs', KEY)
        with self.assertRaisesRegex(ValueError, 'Подключите голос'):
            self.app.reels.start_render('personal', self.pid, 'neural')
        self.secrets.delete('reels-elevenlabs')
        self.store.set_setting('reels_voice', {'voice_id': 'ru1', 'name': 'Руслан'})
        with self.assertRaisesRegex(ValueError, 'Подключите голос'):
            self.app.reels.start_render('personal', self.pid, 'neural')
        self.assertEqual(self.calls, [])

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_neural_builds_final_and_keeps_previous(self):
        self.make_draft()
        self.connect_voice()
        folder = self.app.reels.store.dir('personal', self.pid)
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['status'], v['built']['voice'], v['built']['video']), ('final', 'neural', 'final.mp4'))
        self.assertTrue(v['can_publish'])
        self.assertFalse((folder / 'final.prev.mp4').exists())
        first = (folder / 'final.mp4').read_bytes()
        (folder / 'final.mp4').write_bytes(b'OLD-FINAL')
        (folder / 'final-poster.jpg').write_bytes(b'OLD-POSTER')
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual((folder / 'final.prev.mp4').read_bytes(), b'OLD-FINAL')
        self.assertEqual((folder / 'final-poster.prev.jpg').read_bytes(), b'OLD-POSTER')
        self.assertNotEqual((folder / 'final.mp4').read_bytes(), b'OLD-FINAL')
        self.assertEqual(first, (folder / 'final.mp4').read_bytes())

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_neural_failure_keeps_previous(self):
        self.make_draft()
        self.connect_voice()
        folder = self.app.reels.store.dir('personal', self.pid)
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        (folder / 'final.mp4').write_bytes(b'GOOD')
        before = self.app.reels.view('personal', self.pid)
        import shutil
        shutil.rmtree(folder / 'voice-cache')        # иначе звук возьмётся из кэша и сбоя не будет
        self.calls.clear()
        self.fail_at = 3
        job = self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        after = self.app.reels.view('personal', self.pid)
        self.assertEqual((folder / 'final.mp4').read_bytes(), b'GOOD')
        self.assertFalse((folder / 'final.prev.mp4').exists())
        self.assertEqual(after['status'], before['status'])
        self.assertEqual(after['built'], before['built'])
        self.assertEqual(after['error'], 'Голос не получился (HTTP 429)')
        self.assertEqual(self.store.job(job['id'])['error'], 'Голос не получился (HTTP 429)')
        self.assertNotIn(KEY, json.dumps(after, ensure_ascii=False) + json.dumps(self.store.job(job['id'])))

    def test_rebuild_reuses_voice_of_unchanged_scenes(self):
        self.make_draft()
        self.assertEqual(len(FakeVoice.texts), 4)
        self.app.reels.start_render('personal', self.pid, 'draft')
        self.wait()
        self.assertEqual(len(FakeVoice.texts), 4)                 # ничего не озвучено заново
        st = self.app.reels.store
        reel = st.get('personal', self.pid)
        script = json.loads(json.dumps(reel['script']))
        script['scenes'][2]['voice'] = 'Три другое'
        st.set_script('personal', self.pid, None, script)        # «Пересобрать сцену»: правка одной сцены
        self.app.reels.start_render('personal', self.pid, 'draft')
        self.wait()
        self.assertEqual(FakeVoice.texts[4:], ['Три другое'])
        self.assertEqual(self.app.reels.view('personal', self.pid)['status'], 'draft')

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_neural_rebuild_spends_credits_only_on_changed_scene(self):
        self.make_draft()
        self.connect_voice()
        tts = lambda: [c for c in self.calls if c[0] == 'POST']
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual(len(tts()), 4)
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual(len(tts()), 4)
        st = self.app.reels.store
        script = json.loads(json.dumps(st.get('personal', self.pid)['script']))
        script['scenes'][1]['voice'] = 'Два иначе'
        st.set_script('personal', self.pid, None, script)
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual([json.loads(c[3])['text'] for c in tts()[4:]], ['Два иначе'])
        self.assertEqual(self.app.reels.view('personal', self.pid)['status'], 'final')

    def test_publish_blocked_for_draft_voice(self):
        v = self.make_draft()
        self.assertEqual(v['built']['voice'], 'draft')
        self.assertIs(v['can_publish'], False)
        self.assertIs(self.app.reels.view('personal', 'nope')['can_publish'], False)

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_publish_blocked_when_neural_stale(self):
        self.make_draft()
        self.connect_voice()
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        script = json.loads(json.dumps(v['script']))
        script['scenes'][0]['voice'] = 'Раз раз'
        v = self.app.reels.edit('personal', self.pid, v['revision'], script)
        self.assertTrue(v['stale'])
        self.assertIs(v['can_publish'], False)

    def test_key_never_in_api_output(self):
        base = '/api/reels/voice'
        status, out = self.app.dispatch('POST', base + '/key', {'key': KEY})
        self.assertEqual(status, 200)
        self.assertEqual(self.secrets.values['reels-elevenlabs'], KEY)
        self.assertTrue(out['key_present'])
        status, state = self.app.dispatch('GET', base, {})
        self.assertEqual((status, state['key_present'], state['voice']['engine']), (200, True, 'silero'))
        job = self.app.dispatch('POST', base + '/samples', {})[1]
        self.wait()
        done = self.store.job(job['id'])
        self.assertEqual(done['status'], 'done', done)
        status, state = self.app.dispatch('GET', base, {})
        self.assertEqual([v['id'] for v in state['voices']], ['ru1', 'ru2', 'ml1', 'ml2'])
        self.app.dispatch('POST', base + '/choose', {'voice_id': 'ru2'})
        state = self.app.dispatch('GET', base, {})[1]
        self.assertEqual(state['voice'], {'engine': 'elevenlabs', 'voice_id': 'ru2', 'name': 'Ира'})
        blob = json.dumps([out, state, done], ensure_ascii=False)
        self.assertNotIn(KEY, blob)
        self.assertNotIn('xi-api-key', blob)

    # --- Silero: бесплатный голос на этом Mac -----------------------------------------------------
    def test_voice_defaults_to_silero_aidar(self):
        status, state = self.app.dispatch('GET', '/api/reels/voice', {})
        self.assertEqual((status, state['engine'], state['voice']['voice_id'], state['key_present']), (200, 'silero', 'aidar', False))
        self.assertEqual(state['silero'], {'ok': True, 'voices': ['aidar', 'baya', 'eugene', 'kseniya', 'xenia']})
        health = [c for c in self.silero_calls if c[1] == '/health']
        self.assertEqual((health[0][0], health[0][3]), ('GET', 2))
        self.silero_down = True
        self.assertFalse(self.app.dispatch('GET', '/api/reels/voice', {})[1]['silero']['ok'])

    def test_legacy_elevenlabs_setting_keeps_working(self):
        self.store.set_setting('reels_voice', {'voice_id': 'ru1', 'name': 'Руслан'})
        state = self.app.dispatch('GET', '/api/reels/voice', {})[1]
        self.assertEqual((state['engine'], state['voice']['voice_id']), ('elevenlabs', 'ru1'))

    def test_choose_silero_validated(self):
        base = '/api/reels/voice/choose'
        status, state = self.app.dispatch('POST', base, {'engine': 'silero', 'voice_id': 'baya'})
        self.assertEqual((status, state['engine'], state['voice']['voice_id']), (200, 'silero', 'baya'))
        self.assertEqual(self.store.setting('reels_voice')['engine'], 'silero')
        for bad in ({'engine': 'silero', 'voice_id': '../x'}, {'engine': 'silero', 'voice_id': 'ru1'},
                    {'engine': 'silero'}, {'engine': 'other', 'voice_id': 'xenia'}):
            self.assertEqual(self.app.dispatch('POST', base, bad)[0], 422, bad)
        self.assertEqual(self.store.setting('reels_voice')['voice_id'], 'baya')

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_neural_silero_builds_final_and_is_publishable(self):
        self.make_draft()
        self.silero_calls.clear()
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['status'], v['built']['voice'], v['built']['video']), ('final', 'neural', 'final.mp4'))
        self.assertTrue(v['can_publish'])
        posts = [c for c in self.silero_calls if c[0] == 'POST']
        self.assertEqual(len(posts), 4)
        self.assertTrue(all(c[1] == '/tts?voice=aidar' for c in posts))
        self.assertEqual(self.calls, [], 'ElevenLabs не должен вызываться')
        self.assertEqual(self.secrets.values, {})

    def test_neural_silero_down_fails_with_message(self):
        self.make_draft()
        self.silero_down = True
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertIn('Голос Silero не ответил', v['error'])
        self.assertEqual(v['built']['voice'], 'draft')
        self.assertFalse(v['can_publish'])

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_silero_sample_generated_locally_and_served(self):
        status, served = self.app.dispatch('GET', '/api/reels/voice/sample/silero-baya', {})
        self.assertEqual((status, served.ctype), (200, 'audio/wav'))
        post = [c for c in self.silero_calls if c[0] == 'POST'][0]
        self.assertEqual((post[1], post[2].decode()), ('/tts?voice=baya', 'Чем выше зарплата, тем меньше доля налогов'))
        n = len(self.silero_calls)
        self.app.dispatch('GET', '/api/reels/voice/sample/silero-baya', {})
        self.assertEqual(len(self.silero_calls), n, 'образец берётся из файла')
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice/sample/silero-nope', {})[0], 404)

    # --- Apple (S7) и скорость (S8) ---------------------------------------------------------------
    def test_apple_choose_state_and_compact_milena_refused(self):
        base = '/api/reels/voice/choose'
        state = self.app.dispatch('GET', '/api/reels/voice', {})[1]
        self.assertEqual(state['apple']['voices'], [{'id': 'yuri_enhanced', 'name': 'Yuri (Enhanced)'}])
        status, state = self.app.dispatch('POST', base, {'engine': 'apple', 'voice_id': 'yuri_enhanced'})
        self.assertEqual((status, state['engine'], state['voice']['name']), (200, 'apple', 'Yuri (Enhanced)'))
        for bad in ('milena', 'Milena', '../x', 'nope'):
            self.assertEqual(self.app.dispatch('POST', base, {'engine': 'apple', 'voice_id': bad})[0], 422, bad)

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_neural_apple_builds_final_and_is_publishable(self):
        self.make_draft()
        self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'apple', 'voice_id': 'yuri_enhanced'})
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['status'], v['built']['voice']), ('final', 'neural'))
        self.assertTrue(v['can_publish'])
        self.assertEqual({n for n, _, _ in self.apple_made}, {'Yuri (Enhanced)'})
        self.assertEqual([c for c in self.silero_calls if c[0] == 'POST'], [])

    def test_apple_voice_missing_is_refused(self):
        self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'apple', 'voice_id': 'yuri_enhanced'})
        self.apple_installed = []
        with self.assertRaisesRegex(ValueError, 'Голос macOS не найден'):
            self.app.reels.neural_voice()

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_apple_sample_served(self):
        status, served = self.app.dispatch('GET', '/api/reels/voice/sample/apple-yuri_enhanced', {})
        self.assertEqual((status, served.ctype), (200, 'audio/wav'))
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice/sample/apple-zzz', {})[0], 404)

    def test_speed_validation_and_persistence(self):
        base = '/api/reels/voice/speed'
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice', {})[1]['speed'], 1.15)      # по умолчанию
        for bad in (0.5, 2, 1.51, 1.07, '1.0', None, True, 0.7):
            status, out = self.app.dispatch('POST', base, {'speed': bad})
            self.assertEqual((status, out['error']), (422, 'Скорость речи — от 0,75× до 1,5×'), bad)
        status, state = self.app.dispatch('POST', base, {'speed': 0.9})
        self.assertEqual((status, state['speed']), (200, 0.9))
        state = self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'silero', 'voice_id': 'baya'})[1]
        self.assertEqual((state['speed'], state['voice']['voice_id']), (0.9, 'baya'))
        self.assertEqual(self.app.reels.neural_voice().cache_key, 'silero:v5:baya:s0.90')
        self.assertEqual(self.app.reels.neural_voice().speed, 0.9)

    def test_speed_in_cache_keys_of_every_engine(self):
        self.connect_voice()
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.1})
        r = self.app.reels
        self.assertEqual(r.neural_voice().cache_key, 'elevenlabs:eleven_multilingual_v2:ru1')      # сырой звук кэшируется без скорости
        self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'apple', 'voice_id': 'yuri_enhanced'})
        self.assertEqual(r.neural_voice().cache_key, 'apple:Yuri (Enhanced):s1.10')
        from studio.reels.voice import DraftVoice
        d = DraftVoice('Milena')
        d.speed = 1.1
        self.assertEqual(d.cache_key, 'say:Milena:185:44100:s1.10')
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.0})
        self.assertEqual(r.neural_voice().cache_key, 'apple:Yuri (Enhanced)')

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_speed_changes_audio_length_and_resynthesises(self):
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.0})
        self.make_draft()
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        n = len([c for c in self.silero_calls if c[0] == 'POST'])
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual(len([c for c in self.silero_calls if c[0] == 'POST']), n, 'тот же голос и скорость — из кэша')
        before = self.app.reels.view('personal', self.pid)['built']['durations']
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.5})
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        self.assertEqual(len([c for c in self.silero_calls if c[0] == 'POST']), 2 * n, 'новая скорость — заново')
        after = self.app.reels.view('personal', self.pid)['built']['durations']
        from studio.reels.voice import _gap
        for i, (a, b) in enumerate(zip(after, before)):
            gap = _gap(i, len(after))
            self.assertAlmostEqual(a - gap, (b - gap) / 1.5, delta=0.05)     # длительность — по записи после atempo

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_preview_applies_speed(self):
        status, served = self.app.dispatch('GET', '/api/reels/voice/sample/preview-150', {})
        self.assertEqual((status, served.ctype), (200, 'audio/wav'))
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice/sample/preview-300', {})[0], 422)

    # --- fix round 1 -----------------------------------------------------------------------------
    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_speed_or_voice_change_makes_final_stale_and_blocks_publish(self):
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.0})
        self.make_draft()
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['stale'], v['can_publish']), (False, True))
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.25})
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['stale'], v['can_publish']), (True, False))
        with self.assertRaisesRegex(ValueError, 'Сценарий изменён'):
            self.app.reels._check_ready(self.app.reels.store.get('personal', self.pid))
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.0})
        self.assertFalse(self.app.reels.view('personal', self.pid)['stale'])
        self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'silero', 'voice_id': 'baya'})
        self.assertTrue(self.app.reels.view('personal', self.pid)['stale'])
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['stale'], v['can_publish']), (False, True))

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_elevenlabs_speed_change_costs_no_credits(self):
        self.make_draft()
        self.connect_voice()
        posts = lambda: len([c for c in self.calls if c[0] == 'POST'])
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        paid = posts()
        self.assertEqual(paid, 4)
        for sp in (1.5, 0.75, 1.0):
            self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': sp})
            self.app.reels.start_render('personal', self.pid, 'neural')
            self.wait()
            v = self.app.reels.view('personal', self.pid)
            self.assertEqual((v['status'], v['stale']), ('final', False), sp)
        self.assertEqual(posts(), paid, 'смена скорости не должна озвучивать заново у ElevenLabs')

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_elevenlabs_speed_changes_measured_durations(self):
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.0})
        self.make_draft()
        self.connect_voice()
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        d1 = self.app.reels.view('personal', self.pid)['built']['durations']
        self.app.dispatch('POST', '/api/reels/voice/speed', {'speed': 1.5})
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        d2 = self.app.reels.view('personal', self.pid)['built']['durations']
        from studio.reels.voice import _gap
        for i, (a, b) in enumerate(zip(d2, d1)):
            gap = _gap(i, len(d2))
            self.assertAlmostEqual(a - gap, (b - gap) / 1.5, delta=0.05)

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_concurrent_previews_use_own_temp_files(self):
        import threading
        out, errs = [], []

        def go():
            try:
                out.append(self.app.dispatch('GET', '/api/reels/voice/sample/preview-120', {})[0])
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=go) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((errs, out), ([], [200] * 4))
        folder = Path(self.tmp.name) / 'data' / 'reels' / 'samples'
        self.assertEqual([p.name for p in folder.glob('.preview-*')], [])

    def test_old_silero_server_gets_clear_message(self):
        self.make_draft()
        self.silero = None
        self.app.reels.silero_transport = lambda m, p, b=None, t=60: (404, b'not found') if m == 'POST' else self.silero_ok(m, p, b, t)
        status, out = self.app.dispatch('GET', '/api/reels/voice/sample/silero-baya', {})
        self.assertEqual((status, out['error']), (422, 'Служба голоса устарела — перезапустите её'))

    def silero_ok(self, m, p, b, t):
        return 200, json.dumps({'ok': True, 'voices': ['aidar']}).encode()

    def test_saved_speed_kept_and_default_applies_when_unset(self):
        self.assertEqual(self.app.reels.speed(), 1.15)
        self.store.set_setting('reels_voice', {'engine': 'silero', 'voice_id': 'baya', 'name': 'baya', 'speed': 1.0})
        self.assertEqual(self.app.reels.speed(), 1.0)
        self.assertEqual(self.app.reels.neural_voice().cache_key, 'silero:v5:baya')      # суффикс только при скорости не 1,0
        self.store.set_setting('reels_voice', {'engine': 'silero', 'voice_id': 'baya', 'name': 'baya'})
        self.assertEqual(self.app.reels.speed(), 1.15)
        self.store.set_setting('reels_voice', {'engine': 'silero', 'voice_id': 'baya', 'speed': 0.9})
        self.assertEqual(self.app.reels.speed(), 0.9)

    # --- speech: числа словами для диктора --------------------------------------------------------
    NUM_SCRIPT = {'scenes': [{'type': 'hook', 'screen': 'a', 'voice': 'Раз', 'params': {}},
                             {'type': 'number', 'screen': 'b', 'voice': 'Штраф 10 МРП', 'params': {'value': '10 МРП', 'label': 'x'}},
                             {'type': 'quote', 'screen': 'c', 'voice': 'Три', 'params': {}},
                             {'type': 'outro', 'screen': 'в посте', 'voice': 'Подробный разбор — в посте', 'params': {}}],
                  'caption': 'Подробно — в посте в профиле', 'checked': True}

    def speech_setup(self, answers):
        r = self.app.reels
        r.write_script = lambda post, models, **k: json.loads(json.dumps(self.NUM_SCRIPT))
        self.speech_calls = []

        def fill(script, models):
            from studio.reels import speech as sm
            self.speech_calls.append(len(models))
            model = type('M', (), {'complete': lambda me, messages, schema=None: {'speech': answers.pop(0)(json.loads(messages[-1]['content'])['phrases'])}})()
            return sm.fill_speech(script, [model], sleep=lambda s: None)
        r.fill_speech = fill
        self.store.set_setting('reels_voice', {'engine': 'elevenlabs'})

    def test_make_adds_speech_and_no_revision_bump_on_lazy_fill(self):
        self.speech_setup([lambda ph: ['штраф десять МРП']])
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual([s.get('speech') for s in v['script']['scenes']], [None, 'штраф десять МРП', None, None])
        self.assertEqual((v['check'], v['warnings']), ([], []))

    def test_failed_speech_is_warning_and_does_not_block_render(self):
        self.speech_setup([lambda ph: ['штраф 11 МРП']] * 2)
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual(v['check'], [])
        self.assertEqual([w['scene'] for w in v['warnings']], [1])
        self.assertNotIn('speech', v['script']['scenes'][1])
        self.app.reels.start_render('personal', self.pid, 'draft')          # не блокирует
        self.wait()
        self.assertEqual(self.app.reels.view('personal', self.pid)['status'], 'draft')

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_old_script_gets_speech_lazily_at_neural_render_and_tts_uses_it(self):
        self.speech_setup([])
        self.app.reels.start_make('personal', self.pid)       # речи нет: fill ответит ошибкой -> предупреждение
        self.wait()
        self.speech_setup([lambda ph: ['штраф десять МРП']])
        self.app.dispatch('POST', '/api/reels/voice/choose', {'engine': 'silero', 'voice_id': 'aidar'})
        self.silero_calls.clear()
        rev = self.app.reels.view('personal', self.pid)['revision']
        self.app.reels.start_render('personal', self.pid, 'neural')
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual(v['script']['scenes'][1]['speech'], 'штраф десять МРП')
        self.assertEqual((v['revision'], v['status'], v['stale']), (rev, 'final', False))
        sent = [c[2].decode() for c in self.silero_calls if c[0] == 'POST']
        self.assertIn('штраф десять МРП', sent)
        self.assertNotIn('Штраф 10 МРП', sent)

    def test_editing_voice_clears_speech_unchanged_keeps_it(self):
        self.speech_setup([lambda ph: ['штраф десять МРП']])
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        v = self.app.reels.view('personal', self.pid)
        script = json.loads(json.dumps(v['script']))
        for sc in script['scenes']:
            sc.pop('speech', None)          # редактор страницы speech не присылает
        out = self.app.reels.edit('personal', self.pid, v['revision'], script)
        self.assertEqual(out['script']['scenes'][1].get('speech'), 'штраф десять МРП')
        script['scenes'][1]['voice'] = 'Штраф 20 МРП'
        out = self.app.reels.edit('personal', self.pid, out['revision'], script)
        self.assertNotIn('speech', out['script']['scenes'][1])

    def test_key_validation_and_bad_voice(self):
        for bad in ('', '  ', None, 5, 'a' * 500, 'к\u043b\u044e\u0447'):
            self.assertEqual(self.app.dispatch('POST', '/api/reels/voice/key', {'key': bad})[0], 422)
        self.assertEqual(self.secrets.values, {})
        self.assertEqual(self.app.dispatch('POST', '/api/reels/voice/choose', {'voice_id': '../x'})[0], 422)
        self.assertEqual(self.app.dispatch('POST', '/api/reels/voice/choose', {'voice_id': 'zzz'})[0], 422)

    @unittest.skipUnless(HAVE_FFMPEG, 'нет ffmpeg')
    def test_samples_files_and_route(self):
        self.secrets.set('reels-elevenlabs', KEY)
        job = self.app.dispatch('POST', '/api/reels/voice/samples', {})[1]
        self.wait()
        self.assertEqual(self.store.job(job['id'])['status'], 'done')
        posts = [c for c in self.calls if c[0] == 'POST']
        self.assertEqual(len(posts), 4)
        for c in posts:
            self.assertEqual(json.loads(c[3])['text'], 'Чем выше зарплата, тем меньше доля налогов')
        status, served = self.app.dispatch('GET', '/api/reels/voice/sample/ru1', {})
        self.assertEqual((status, served.ctype, served.body), (200, 'audio/mpeg', self.mp3))
        folder = Path(self.tmp.name) / 'data' / 'reels' / 'samples'
        self.assertTrue((folder / 'ru1.mp3').is_file())
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice/sample/en1', {})[0], 404)
        self.assertEqual(self.app.dispatch('GET', '/api/reels/voice/sample/..%2Fx', {})[0], 404)

    def test_samples_without_key(self):
        status, out = self.app.dispatch('POST', '/api/reels/voice/samples', {})
        self.assertEqual((status, out['error']), (422, 'Подключите голос в «Настройках»'))

    def test_video_route_serves_range(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        base = f'/api/reels/personal/{self.pid}'
        status, full = self.app.dispatch('GET', base + '/video', {})
        self.assertEqual((status, full.ctype, len(full.body)), (200, 'video/mp4', 100))
        status, part = self.app.dispatch('GET', base + '/video', {'range': 'bytes=10-19'})
        self.assertEqual(status, 206)
        self.assertEqual(part.body, bytes(range(10, 20)))
        self.assertEqual(part.headers['Content-Range'], 'bytes 10-19/100')
        status, tail = self.app.dispatch('GET', base + '/video', {'range': 'bytes=90-'})
        self.assertEqual((status, len(tail.body)), (206, 10))
        self.assertEqual(self.app.dispatch('GET', base + '/video', {'range': 'bytes=500-'})[0], 416)
        status, poster = self.app.dispatch('GET', base + '/poster', {})
        self.assertEqual((status, poster.ctype), (200, 'image/jpeg'))
        self.assertEqual(self.app.dispatch('GET', f'/api/reels/personal/{self.pid}/../x', {})[0], 404)

    def test_files_come_from_built_names_only(self):
        self.app.reels.start_make('personal', self.pid)
        self.wait()
        self.app.reels.store.set_built('personal', self.pid, {'script_revision': 1, 'voice': 'draft', 'video': '../../db',
                                                              'poster': 'p.jpg', 'duration': 1})
        self.assertEqual(self.app.dispatch('GET', f'/api/reels/personal/{self.pid}/video', {})[0], 404)

    def test_pick_and_personal_lists_include_reel(self):
        m = self.store.create_pick({'title': 'Пост', 'category': 'life', 'body': 'Текст', 'origin_url': 'https://x.kz/a',
                                    'pick': {'run': 1, 'series': {'slug': 's', 'title': 'Серия Н', 'order': 1}}})
        self.assertEqual(self.app.reels.owner('pick', m['id'])['series'], 'Серия Н')
        self.assertTrue(self.app.reels.owner('pick', m['id'])['ai_note'])
        self.app.reels.start_make('pick', m['id'])
        self.wait()
        status, picks = self.app.dispatch('GET', '/api/picks', {})
        posts = [p for k in ('waiting', 'chosen') for p in picks[k]] + [p for b in picks['series'] for p in b['posts']]
        self.assertEqual([p['reel']['status'] for p in posts if p['id'] == m['id']], ['draft'])
        status, personal = self.app.dispatch('GET', '/api/personal', {})
        self.assertEqual(personal['drafts'][0]['reel']['status'], 'empty')
        self.assertEqual(self.app.dispatch('GET', f'/api/reels/pick/{m["id"]}', {})[1]['status'], 'draft')

    def test_cloud_reels_model_without_consent_explains_where(self):
        from studio.server import Application
        self.app.reel_models = Application.reel_models.__get__(self.app)
        p = self.app.profiles.save({'name': 'Облако', 'kind': 'cloud', 'base_url': 'https://api.example.com/v1', 'model': 'm'})
        self.store.set_setting('roles', {'reels': p['id']})
        status, out = self.app.dispatch('POST', f'/api/reels/personal/{self.pid}/make', {})
        self.assertEqual(status, 422)
        self.assertIn('Отметьте «Готовить выпуск автоматически» в расписании и подтвердите облачную модель для Reels', out['error'])
        self.assertIsNone(self.store.active_job('reel:' + self.pid))
        self.store.set_setting('daily_schedule', {'enabled': False, 'time': '08:00', 'weekdays': [0],
                                                  'cloud_consent': {p['id']: p['revision']}})
        self.assertEqual(len(self.app.reel_models()), 1)       # разрешение из расписания покрывает роль роликов

    def test_published_reel_refuses_make_and_render(self):
        self.make_draft()
        self.app.reels.store.set_status('personal', self.pid, 'published')
        for call in (lambda: self.app.reels.start_make('personal', self.pid),
                     lambda: self.app.reels.start_render('personal', self.pid, 'draft')):
            with self.assertRaisesRegex(ValueError, 'Ролик уже опубликован'):
                call()
        self.assertIsNone(self.store.active_job('reel:' + self.pid))
        self.assertEqual(self.app.dispatch('POST', f'/api/reels/personal/{self.pid}/make', {})[0], 422)

    def test_restart_resets_orphan_busy_status(self):
        self.make_draft()
        st = self.app.reels.store
        st.set_status('personal', self.pid, 'rendering')
        from studio.reels.service import Reels
        Reels(self.app)
        reel = st.get('personal', self.pid)
        self.assertEqual((reel['status'], reel['error']), ('failed', 'Сборка прервана перезапуском'))
        self.assertTrue(reel['script'])

    def test_view_repairs_orphan_busy_status(self):
        self.make_draft()
        st = self.app.reels.store
        st.set_status('personal', self.pid, 'scripting')
        v = self.app.reels.view('personal', self.pid)
        self.assertEqual((v['status'], v['error'], v['busy']), ('failed', 'Сборка прервана перезапуском', None))
        self.assertEqual(st.get('personal', self.pid)['status'], 'failed')
        self.assertEqual(self.app.dispatch('GET', '/api/personal', {})[1]['drafts'][0]['reel']['status'], 'failed')

    def test_busy_status_with_job_is_left_alone(self):
        self.make_draft()
        st = self.app.reels.store
        st.set_status('personal', self.pid, 'rendering')
        self.store.reserve_job('reel:' + self.pid, dict(id='j9', material_id='reel:' + self.pid, task='reel_render', status='running'))
        self.assertEqual(self.app.reels.view('personal', self.pid)['status'], 'rendering')
        from studio.reels.service import Reels
        Reels(self.app)
        self.assertEqual(st.get('personal', self.pid)['status'], 'rendering')

    def test_missing_or_archived_owner(self):
        for call in (lambda: self.app.reels.owner('personal', 'нет'), lambda: self.app.reels.start_make('pick', 'x')):
            with self.assertRaises(KeyError):
                call()
        m = self.store.create_pick({'title': 'П', 'category': 'life', 'body': 'Т', 'origin_url': 'https://x.kz/b', 'pick': {'run': 1}})
        self.store.archive(m['id'], m['revision'], True)
        with self.assertRaises(KeyError):
            self.app.reels.owner('pick', m['id'])


class FakeClient:
    def __init__(self):
        self.calls = []
        self.fail = {}        # (метод, площадка) -> исключение
        self.pending = 0
        self.stuck = False    # Instagram так и не обработал видео

    def create_reel(self, iid, platform, video, caption, ai_generated, pending=None):
        self.calls.append(('reel', platform, Path(video).name, caption, ai_generated, bool(pending)))
        if self.fail.get(('reel', platform)):
            raise self.fail[('reel', platform)]
        if self.stuck:
            return {'pending': True, 'creation': 'c1'}
        if self.pending and not pending:
            self.pending -= 1
            return {'pending': True, 'creation': 'c1'}
        return {'post_id': 'P-' + platform, 'integration_id': iid, 'platform': platform}

    def add_comment(self, iid, platform, post_id, text):
        self.calls.append(('comment', platform, post_id, text))
        if self.fail.get(('comment', platform)):
            raise self.fail[('comment', platform)]
        return 'C-' + platform


class ReelsDeliverTests(unittest.TestCase):
    transport = ReelsServiceTests.transport
    silero = ReelsServiceTests.silero
    connect_voice = ReelsServiceTests.connect_voice
    fake_render = ReelsServiceTests.fake_render
    tearDown = ReelsServiceTests.tearDown
    wait = ReelsServiceTests.wait

    def setUp(self):
        ReelsServiceTests.setUp(self)
        self.client = FakeClient()
        self.app.accounts.client = lambda expected_revision=None: self.client
        self.accounts = [{'id': 'i-' + p, 'platform': p, 'name': p, 'verified': True, 'key_present': True}
                         for p in ('telegram', 'facebook', 'instagram')]
        self.app.pick_targets = lambda: list(self.accounts)
        r = self.app.reels
        self.sleeps = []
        r.sleep = self.sleeps.append
        self.translated = []
        r.translate = lambda text: (self.translated.append(text), self.kk)[1]
        self.kk = 'Қысқаша: 15% салық'
        self.script = dict(SCRIPT, caption='Подробно: 15% налог')
        r.write_script = lambda post, models, **k: dict(self.script)

    def ready(self, owner=None, kind='personal', voice='neural'):
        owner = owner or self.pid
        r = self.app.reels
        r.start_make(kind, owner)
        self.wait()
        if voice == 'neural':    # настоящая чистовая сборка (озвучка подставная): final.mp4 и построенная запись built
            real, r.neural_voice = r.neural_voice, FakeVoice
            try:
                r.start_render(kind, owner, 'neural')
                self.wait()
            finally:
                r.neural_voice = real
            from studio.reels.voice import voice_signature
            b = r.store.get(kind, owner)['built']       # подпись как у настоящего чистового голоса: сборка не «устарела»
            r.store.set_built(kind, owner, {**b, 'voice_sig': voice_signature(r.neural_voice())})
        r.store.set_status(kind, owner, 'final' if voice == 'neural' else 'draft')
        return owner

    def deliver(self, platforms, owner=None, kind='personal'):
        self.app.reels.start_deliver(kind, owner or self.pid, platforms)
        self.wait()
        return self.app.reels.store.get(kind, owner or self.pid)

    def test_deliver_instagram_facebook_with_kk_comment(self):
        self.ready()
        reel = self.deliver(['instagram', 'facebook'])
        sent = [c for c in self.client.calls if c[0] == 'reel']
        self.assertEqual({c[1] for c in sent}, {'instagram', 'facebook'})
        self.assertTrue(all(c[4] is True and c[2] == 'final.mp4' for c in sent))
        self.assertEqual(reel['platforms'], ['instagram', 'facebook'])
        for p in ('instagram', 'facebook'):
            d = reel['deliveries'][p]
            self.assertEqual((d['status'], d['post_id'], d['comment']['status']), ('published', 'P-' + p, 'published'))
        comments = [c for c in self.client.calls if c[0] == 'comment']
        self.assertEqual(len(comments), 2)
        self.assertTrue(comments[0][3].startswith('🇰🇿 Қысқаша: 15% салық'))
        self.assertEqual(self.translated, ['Подробно: 15% налог'])   # переведено один раз на обе площадки
        self.assertEqual(reel['kk_caption'], self.kk)
        self.assertEqual(reel['status'], 'published')

    def test_no_ai_line_for_author_post_but_flag_set(self):
        from studio.morning import AI_NOTE
        self.ready()
        self.deliver(['instagram'])
        call = [c for c in self.client.calls if c[0] == 'reel'][0]
        self.assertEqual(call[3], 'Подробно: 15% налог')
        self.assertTrue(call[4])
        m = self.store.create_pick({'title': 'П', 'category': 'life', 'body': 'Т', 'origin_url': 'https://x.kz/c', 'pick': {'run': 1}})
        self.client.calls.clear()
        self.ready(m['id'], 'pick')
        self.deliver(['instagram'], m['id'], 'pick')
        call = [c for c in self.client.calls if c[0] == 'reel'][0]
        self.assertEqual(call[3], 'Подробно: 15% налог\n\n' + AI_NOTE['ru'])
        self.assertTrue(call[4])

    def test_draft_or_stale_reel_refused(self):
        self.ready(voice='draft')
        with self.assertRaisesRegex(ValueError, 'Сначала озвучьте ролик чисто'):
            self.app.reels.start_deliver('personal', self.pid, ['instagram'])
        r = self.app.reels
        reel = r.store.get('personal', self.pid)
        r.store.set_built('personal', self.pid, {**reel['built'], 'voice': 'neural'})
        r.edit('personal', self.pid, reel['revision'], new_scenes(self.script))
        with self.assertRaisesRegex(ValueError, 'Сценарий изменён — пересоберите ролик'):
            r.start_deliver('personal', self.pid, ['instagram'])
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.store.active_job('reel:' + self.pid))

    def test_unconnected_or_empty_platforms_refused(self):
        self.ready()
        self.accounts = [a for a in self.accounts if a['platform'] != 'facebook']
        with self.assertRaisesRegex(ValueError, 'не подключена'):
            self.app.reels.start_deliver('personal', self.pid, ['facebook'])
        with self.assertRaises(ValueError):
            self.app.reels.start_deliver('personal', self.pid, [])

    def test_kk_caption_number_mismatch_skips_comment(self):
        self.ready()
        self.kk = 'Қысқаша: 16% салық'
        reel = self.deliver(['instagram'])
        d = reel['deliveries']['instagram']
        self.assertEqual(d['status'], 'published')
        self.assertEqual(d['comment']['status'], 'failed')
        self.assertEqual(d['comment']['error'], 'Перевод исказил числа')
        self.assertFalse([c for c in self.client.calls if c[0] == 'comment'])
        self.assertNotIn('kk_caption', reel)

    def test_kk_caption_numbers_compared_as_multiset(self):
        self.script = dict(SCRIPT, caption='Подробно: 15% налог и 3 МРП')
        self.kk = '3 МРП және 15% салық'          # казахский порядок слов другой — числа те же
        self.ready()
        d = self.deliver(['instagram'])['deliveries']['instagram']
        self.assertEqual(d['comment']['status'], 'published')
        self.kk = '3 МРП және 3 МРП'
        self.assertEqual(self.app.reels._kk_caption('personal', self.pid, 'Другая: 15% и 3 МРП'), (None, 'Перевод исказил числа'))

    def test_empty_translation_skips_comment(self):
        self.ready()
        self.kk = ''
        d = self.deliver(['facebook'])['deliveries']['facebook']
        self.assertEqual((d['status'], d['comment']['status']), ('published', 'failed'))
        self.assertTrue(d['comment']['error'])

    def test_never_twice_and_retry_only_failed(self):
        self.ready()
        self.client.fail[('reel', 'facebook')] = DeliveryRejected('Страница отклонила ролик')
        self.client.fail[('comment', 'instagram')] = ValueError('Нет доступа')
        reel = self.deliver(['instagram', 'facebook'])
        self.assertEqual(reel['deliveries']['facebook']['status'], 'failed')
        self.assertEqual(reel['deliveries']['instagram']['comment']['status'], 'failed')
        self.assertEqual(reel['status'], 'published')
        self.client.calls.clear()
        self.client.fail.clear()
        self.app.reels.retry('personal', self.pid, 'instagram')   # только комментарий
        self.wait()
        self.assertEqual([c[0] for c in self.client.calls], ['comment'])
        self.client.calls.clear()
        self.app.reels.retry('personal', self.pid, 'facebook')
        self.wait()
        reel = self.app.reels.store.get('personal', self.pid)
        self.assertEqual([c[:2] for c in self.client.calls], [('reel', 'facebook'), ('comment', 'facebook')])
        self.assertEqual(reel['deliveries']['facebook']['status'], 'published')
        self.client.calls.clear()
        self.deliver(['instagram', 'facebook'])        # всё вышло: повторно ничего не уходит
        self.assertEqual(self.client.calls, [])
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'instagram')

    def test_unknown_is_not_retried(self):
        from studio.delivery import DeliveryUnknown
        self.ready()
        self.client.fail[('reel', 'instagram')] = DeliveryUnknown('Ответа нет')
        reel = self.deliver(['instagram'])
        self.assertEqual(reel['deliveries']['instagram']['status'], 'unknown')
        self.assertNotEqual(reel['status'], 'published')
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'instagram')
        self.client.calls.clear()
        self.deliver(['instagram'])
        self.assertEqual(self.client.calls, [])

    def test_telegram_only_when_checked(self):
        self.ready()
        reel = self.deliver(['instagram', 'facebook'])
        self.assertNotIn('telegram', reel['deliveries'])
        self.assertFalse([c for c in self.client.calls if c[1] == 'telegram'])
        self.deliver(['telegram'])
        tg = [c for c in self.client.calls if c[1] == 'telegram']
        self.assertEqual([c[0] for c in tg], ['reel'])   # без казахского комментария
        self.assertEqual(self.app.reels.store.get('personal', self.pid)['platforms'], ['telegram'])

    def test_pending_is_polled(self):
        self.ready()
        self.client.pending = 1
        reel = self.deliver(['instagram'])
        self.assertEqual(self.sleeps, [30])
        self.assertEqual(reel['deliveries']['instagram']['status'], 'published')

    def test_pending_polled_for_client_window_then_failed(self):
        self.ready()
        self.client.stuck = True
        d = self.deliver(['instagram'])['deliveries']['instagram']
        self.assertEqual(self.sleeps, [30] * 20)
        self.assertEqual((d['status'], d['error']), ('failed', 'Instagram не обработал видео'))
        self.client.stuck = False
        self.app.reels.retry('personal', self.pid, 'instagram')      # публикация не вызывалась: повтор безопасен
        self.wait()
        self.assertEqual(self.app.reels.store.get('personal', self.pid)['deliveries']['instagram']['status'], 'published')

    def test_comment_retry_uses_published_caption(self):
        self.ready()
        self.client.fail[('comment', 'instagram')] = ValueError('Нет доступа')
        reel = self.deliver(['instagram'])
        self.assertEqual(reel['deliveries']['instagram']['caption'], 'Подробно: 15% налог')
        self.client.fail.clear()
        self.client.calls.clear()
        self.translated.clear()
        r = self.app.reels
        r.store.set_status('personal', self.pid, 'final')   # правка после публикации (статус сброшен вручную)
        r.edit('personal', self.pid, reel['revision'], {**self.script, 'caption': 'Совсем другое: 20% налог'})
        r.retry('personal', self.pid, 'instagram')
        self.wait()
        self.assertEqual(self.translated, [])                       # kk_caption уже переведён для вышедшей подписи
        comments = [c for c in self.client.calls if c[0] == 'comment']
        self.assertEqual(len(comments), 1)
        self.assertIn('Қысқаша: 15% салық', comments[0][3])
        self.assertEqual([c[0] for c in self.client.calls], ['comment'])

    def test_edit_between_check_and_reservation_refused(self):
        self.ready()
        r = self.app.reels
        real = r._job

        def job(*a, **k):
            reel = r.store.get('personal', self.pid)
            r.edit('personal', self.pid, reel['revision'], new_scenes(self.script))
            return real(*a, **k)
        r._job = job
        with self.assertRaisesRegex(ValueError, 'Сценарий изменён'):
            r.start_deliver('personal', self.pid, ['instagram'])
        self.wait()
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.store.active_job('reel:' + self.pid))

    def test_record_failure_after_publish_never_becomes_failed(self):
        self.ready()
        store = self.app.reels.store
        real = store.set_delivery
        state = {'n': 0}

        def flaky(kind, owner, platform, record):
            if record.get('note') == 'отправляется':
                return real(kind, owner, platform, record)
            state['n'] += 1
            if state['n'] == 1:
                raise RuntimeError('диск')
            return real(kind, owner, platform, record)
        store.set_delivery = flaky
        reel = self.deliver(['facebook'])
        d = reel['deliveries']['facebook']
        self.assertEqual((d['status'], d['post_id']), ('published', 'P-facebook'))
        self.client.calls.clear()
        self.deliver(['facebook'])
        self.assertFalse([c for c in self.client.calls if c[0] == 'reel'])
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'facebook')

    def test_marker_stays_when_final_writes_fail(self):
        self.ready()
        store = self.app.reels.store
        real = store.set_delivery

        def flaky(kind, owner, platform, record):
            if record.get('status') == 'published' or (record.get('comment') or {}).get('status') in ('published', 'failed'):
                raise RuntimeError('диск')
            return real(kind, owner, platform, record)
        store.set_delivery = flaky
        job = self.app.reels.start_deliver('personal', self.pid, ['facebook'])
        self.wait()
        self.assertEqual(self.store.job(job['id'])['status'], 'failed')
        self.assertIn('Ролик опубликован, итог не сохранён', self.store.job(job['id'])['error'])
        d = store.get('personal', self.pid)['deliveries']['facebook']
        self.assertEqual((d['status'], d['note']), ('unknown', 'отправляется'))
        store.set_delivery = real
        self.client.calls.clear()
        self.deliver(['facebook'])
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'facebook')
        self.assertFalse([c for c in self.client.calls if c[0] == 'reel'])

    def test_marker_write_failure_sends_nothing(self):
        self.ready()
        store = self.app.reels.store

        def broken(*a):
            raise RuntimeError('диск')
        store.set_delivery = broken
        job = self.app.reels.start_deliver('personal', self.pid, ['instagram', 'facebook'])
        self.wait()
        self.assertEqual(self.store.job(job['id'])['status'], 'failed')
        self.assertEqual(self.client.calls, [])

    def test_unexpected_error_after_marker_is_unknown(self):
        self.ready()
        self.client.fail[('reel', 'instagram')] = RuntimeError('баг клиента')
        d = self.deliver(['instagram'])['deliveries']['instagram']
        self.assertEqual((d['status'], d['error']), ('unknown', 'Не удалось подтвердить отправку'))
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'instagram')

    def test_status_published_even_when_other_platform_record_lost(self):
        self.ready()
        store = self.app.reels.store
        real = store.set_delivery

        def flaky(kind, owner, platform, record):
            if platform == 'facebook' and record.get('note') != 'отправляется':
                raise RuntimeError('диск')
            return real(kind, owner, platform, record)
        store.set_delivery = flaky
        job = self.app.reels.start_deliver('personal', self.pid, ['instagram', 'facebook'])
        self.wait()
        self.assertEqual(self.store.job(job['id'])['status'], 'failed')
        self.assertEqual(store.get('personal', self.pid)['status'], 'published')

    def test_routes(self):
        self.ready()
        status, job = self.app.reels.route('POST', ['api', 'reels', 'personal', self.pid, 'deliver'], {'platforms': ['facebook']})
        self.assertEqual(status, 202)
        self.wait()
        self.assertEqual(self.app.reels.view('personal', self.pid)['deliveries']['facebook']['status'], 'published')

    def test_pick_material_view_has_reel_and_survives_corrupt_row(self):
        m = self.store.create_pick({'title': 'Пост', 'category': 'life', 'body': 'Текст', 'origin_url': 'https://x.kz/lib',
                                    'pick': {'run': 1}})
        plain = self.store.create('Обычный', 'life', 'Текст')
        status, got = self.app.dispatch('GET', f'/api/materials/{m["id"]}', {})
        self.assertEqual(status, 200)
        self.assertEqual(got['reel']['status'], 'empty')
        self.assertNotIn('script', got['reel'])
        self.assertIn('has_script', got['reel'])
        self.assertNotIn('reel', self.app.dispatch('GET', f'/api/materials/{plain["id"]}', {})[1])
        self.app.reels.start_make('pick', m['id'])
        self.wait()
        with self.store.connect() as con:
            con.execute("UPDATE reels SET data='{broken'")
        status, got = self.app.dispatch('GET', f'/api/materials/{m["id"]}', {})
        self.assertEqual(status, 200)
        self.assertEqual(got['reel']['error'], 'Ролик не читается')
        self.assertEqual(got['title'], 'Пост')


class ReelsMinorTests(unittest.TestCase):
    """Мелкие доработки: вид, закрытие заданий, снятие с плана, разбор неясной отправки."""
    transport = ReelsServiceTests.transport
    silero = ReelsServiceTests.silero
    connect_voice = ReelsServiceTests.connect_voice
    fake_render = ReelsServiceTests.fake_render
    tearDown = ReelsServiceTests.tearDown
    wait = ReelsServiceTests.wait
    setUp = ReelsDeliverTests.setUp
    ready = ReelsDeliverTests.ready
    deliver = ReelsDeliverTests.deliver

    def test_view_always_has_check_and_missing_post_is_404(self):
        self.app.reels.store.create('personal', self.pid)
        self.assertEqual(self.app.reels.view('personal', self.pid)['check'], [])
        self.assertEqual(self.app.dispatch('GET', f'/api/reels/personal/{self.pid}', {})[0], 200)
        self.assertEqual(self.app.dispatch('GET', '/api/reels/personal/no-such', {})[0], 404)
        self.assertEqual(self.app.dispatch('GET', '/api/reels/pick/no-such', {})[0], 404)

    def test_job_not_left_queued_when_submit_fails(self):
        self.ready()
        r = self.app.reels

        def boom(*a, **k):
            raise RuntimeError('executor down')
        real = self.app.reel_executor.submit
        self.app.reel_executor.submit = boom
        try:
            for call in (lambda: r.start_make('personal', self.pid), lambda: r.start_render('personal', self.pid, 'draft'),
                         lambda: r.start_deliver('personal', self.pid, ['instagram'])):
                with self.assertRaises(RuntimeError):
                    call()
                self.assertIsNone(self.store.active_job('reel:' + self.pid))
        finally:
            self.app.reel_executor.submit = real

    def test_job_not_left_queued_when_create_fails(self):
        r = self.app.reels
        r.store.create = lambda *a: (_ for _ in ()).throw(RuntimeError('db'))
        with self.assertRaises(RuntimeError):
            r.start_make('personal', self.pid)
        self.assertIsNone(self.store.active_job('reel:' + self.pid))

    def test_retry_closes_job_when_submit_fails(self):
        self.ready()
        self.client.fail[('reel', 'instagram')] = __import__('studio.delivery', fromlist=['x']).DeliveryRejected('нет')
        self.deliver(['instagram'])
        self.app.reel_executor.submit = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down'))
        with self.assertRaises(RuntimeError):
            self.app.reels.retry('personal', self.pid, 'instagram')
        self.assertIsNone(self.store.active_job('reel:' + self.pid))

    def test_edit_refused_when_job_appears_inside_transaction(self):
        self.ready()
        r = self.app.reels
        real = self.app.store.active_job
        calls = []

        def active(mid):
            calls.append(mid)
            return None if len(calls) == 1 else {'id': 'j', 'task': 'reel_render'}
        self.app.store.active_job = active
        reel = r.store.get('personal', self.pid)
        before = reel['script']
        with self.assertRaisesRegex(Conflict, 'Дождитесь окончания'):
            r.edit('personal', self.pid, reel['revision'], new_scenes(self.script))
        self.app.store.active_job = real
        self.assertEqual(r.store.get('personal', self.pid)['script'], before)

    def _plan_reel(self):
        self.ready()
        r = self.app.reels
        r.store.change('personal', self.pid, None, lambda x: x.update(plan_at='2099-01-01T10:00', status='planned',
                                                                       suggest_at='2099-01-01T09:00', same_day_confirmed='2099-01-01'))
        return r

    def test_planned_reel_unplanned_when_new_script_fails_check(self):
        r = self._plan_reel()
        bad = copy.deepcopy(self.script)
        bad['scenes'][1]['screen'] = '999 млн'
        bad['checked'] = False
        r.write_script = lambda post, models, **k: copy.deepcopy(bad)
        r.start_make('personal', self.pid)
        self.wait()
        reel = r.store.get('personal', self.pid)
        self.assertIsNone(reel['plan_at'])
        self.assertIsNone(reel['same_day_confirmed'])
        self.assertEqual((reel['status'], reel['error']), ('script', 'Ролик снят с плана: сценарий не прошёл проверку'))
        self.assertTrue(reel['check'])

    def test_planned_reel_unplanned_when_scripting_fails(self):
        r = self._plan_reel()
        r.write_script = lambda post, models, **k: (_ for _ in ()).throw(ValueError('Модель не ответила'))
        r.start_make('personal', self.pid)
        self.wait()
        reel = r.store.get('personal', self.pid)
        self.assertIsNone(reel['plan_at'])
        self.assertEqual((reel['status'], reel['error']), ('failed', 'Ролик снят с плана: сценарий не прошёл проверку'))

    def test_planned_reel_stays_planned_when_new_script_good(self):
        r = self._plan_reel()
        r.start_make('personal', self.pid)
        self.wait()
        reel = r.store.get('personal', self.pid)
        self.assertEqual((reel['status'], reel['plan_at']), ('planned', '2099-01-01T10:00'))

    def test_caption_edit_does_not_make_video_stale(self):
        self.ready()
        r = self.app.reels
        reel = r.store.get('personal', self.pid)
        r._problems = lambda script, post: []      # учебный сценарий формой не годится; здесь важна только подпись
        out = r.edit('personal', self.pid, reel['revision'], {**self.script, 'caption': 'Иначе\nПодробно — в посте в профиле'})
        self.assertFalse(out['stale'])
        self.assertTrue(out['can_publish'])
        self.assertEqual(r.store.get('personal', self.pid)['revision'], reel['revision'] + 1)
        self.assertEqual(self.deliver(['instagram'])['deliveries']['instagram']['status'], 'published')
        self.assertEqual([c for c in self.client.calls if c[0] == 'reel'][0][3], 'Иначе\nПодробно — в посте в профиле')

    def test_caption_with_errors_cannot_be_published(self):
        from studio.delivery import DeliveryRejected as Rej
        self.ready()
        r = self.app.reels
        reel = r.store.get('personal', self.pid)
        for caption in ('Иначе 99%\nПодробно — в посте в профиле', 'Без нужной строки'):
            out = r.edit('personal', self.pid, r.store.get('personal', self.pid)['revision'], {**self.script, 'caption': caption})
            self.assertFalse(out['stale'])
            with self.assertRaisesRegex(ValueError, 'Исправьте ошибки в сценарии'):
                r.start_deliver('personal', self.pid, ['instagram'])
            self.assertIsNone(self.store.active_job('reel:' + self.pid))
        self.assertEqual(self.client.calls, [])
        # повтор неудавшейся отправки тоже не обходит проверку
        r.store.set_delivery('personal', self.pid, 'instagram', {'status': 'failed', 'error': 'x'})
        with self.assertRaisesRegex(ValueError, 'Исправьте ошибки в сценарии'):
            r.retry('personal', self.pid, 'instagram')
        self.assertEqual(self.client.calls, [])

    def test_scene_edit_makes_video_stale_and_revert_clears_it(self):
        self.ready()
        r = self.app.reels
        reel = r.store.get('personal', self.pid)
        out = r.edit('personal', self.pid, reel['revision'], new_scenes(self.script))
        self.assertTrue(out['stale'])
        self.assertFalse(out['can_publish'])
        back = r.edit('personal', self.pid, out['revision'], self.script)
        self.assertFalse(back['stale'])

    def test_legacy_built_without_hash_uses_revision(self):
        self.ready()
        r = self.app.reels
        reel = r.store.get('personal', self.pid)
        built = {k: v for k, v in reel['built'].items() if k != 'scenes_hash'}
        r.store.set_built('personal', self.pid, built)
        self.assertFalse(r.view('personal', self.pid)['stale'])
        r.edit('personal', self.pid, reel['revision'], {**self.script, 'caption': 'Иначе'})
        self.assertTrue(r.view('personal', self.pid)['stale'])

    def test_plan_without_instagram_or_facebook_says_what_to_do(self):
        self.ready()
        self.accounts[:] = [a for a in self.accounts if a['platform'] == 'telegram']
        with self.assertRaises(ValueError) as cm:
            self.app.reels.plan('personal', self.pid, '2099-01-01T10:00')
        self.assertEqual(str(cm.exception), 'Подключите Instagram или страницу Facebook в «Настройках»')

    def test_client_value_error_after_marker_keeps_unknown_with_reason(self):
        self.ready()
        self.client.fail[('reel', 'instagram')] = ValueError('Файл ролика не найден')
        d = self.deliver(['instagram'])['deliveries']['instagram']
        self.assertEqual((d['status'], d['error']), ('unknown', 'Файл ролика не найден'))
        with self.assertRaisesRegex(ValueError, 'Повторять нечего'):
            self.app.reels.retry('personal', self.pid, 'instagram')

    def test_store_get_failure_after_loop_is_reported_not_lost(self):
        self.ready()
        store = self.app.reels.store
        real = store.get
        state = {'after': False}
        sd = store.set_delivery

        def mark(*a, **k):
            r = sd(*a, **k)
            if a[3].get('status') == 'published':
                state['after'] = True
            return r
        store.set_delivery = mark

        def get(kind, owner):
            if state['after']:
                raise RuntimeError('db')
            return real(kind, owner)
        store.get = get
        job = self.app.reels.start_deliver('personal', self.pid, ['instagram'])
        self.wait()
        self.assertEqual(self.store.job(job['id'])['status'], 'done')

    def _unknown(self, platform='instagram'):
        from studio.delivery import DeliveryUnknown
        self.ready()
        self.client.fail[('reel', platform)] = DeliveryUnknown('Ответа нет')
        self.deliver([platform])
        self.client.fail.clear()
        self.client.calls.clear()

    def test_resolve_unknown_as_published(self):
        self._unknown()
        r = self.app.reels
        status, out = self.app.dispatch('POST', f'/api/reels/personal/{self.pid}/resolve',
                                        {'platform': 'instagram', 'outcome': 'published', 'url': 'https://instagram.com/reel/X/'})
        self.assertEqual(status, 200)
        d = out['deliveries']['instagram']
        self.assertEqual((d['status'], d['url'], d['resolved']), ('published', 'https://instagram.com/reel/X/', 'author'))
        self.assertEqual(out['status'], 'published')
        self.deliver(['instagram'])
        self.assertEqual(self.client.calls, [])                   # второй раз не уходит

    def test_resolve_unknown_as_failed_allows_retry(self):
        self._unknown()
        r = self.app.reels
        out = r.resolve('personal', self.pid, 'instagram', 'failed')
        self.assertEqual(out['deliveries']['instagram']['status'], 'failed')
        self.assertNotEqual(out['status'], 'published')
        r.retry('personal', self.pid, 'instagram')
        self.wait()
        self.assertEqual(r.store.get('personal', self.pid)['deliveries']['instagram']['status'], 'published')

    def test_resolve_only_for_unknown_and_valid_input(self):
        self.ready()
        r = self.app.reels
        with self.assertRaisesRegex(ValueError, 'уже известен'):
            r.resolve('personal', self.pid, 'instagram', 'published')
        self._unknown()
        for bad in (('instagram', 'maybe', None), ('myspace', 'published', None), ('instagram', 'published', 'javascript:x'),
                    ('instagram', 'published', 5)):
            with self.assertRaises(ValueError, msg=bad):
                r.resolve('personal', self.pid, *bad)
        self.assertEqual(r.store.get('personal', self.pid)['deliveries']['instagram']['status'], 'unknown')
        with self.assertRaises(KeyError):
            r.resolve('personal', 'no-such', 'instagram', 'failed')

    def test_resolve_refused_while_job_runs(self):
        self._unknown()
        job = dict(id='j1', material_id='reel:' + self.pid, task='reel_deliver', status='running', message='', created_at='x', error=None)
        self.store.reserve_job('reel:' + self.pid, job)
        with self.assertRaises(Conflict):
            self.app.reels.resolve('personal', self.pid, 'instagram', 'failed')


if __name__ == '__main__':
    unittest.main()


class KkTranslateReasonTests(unittest.TestCase):
    def test_model_failure_reason_is_named(self):
        from unittest import mock
        from studio.reels import service as svc
        class Fake:
            def __init__(self, *a, **k): self.errors = ['claude-opus-5-5: MorningError: overloaded_error (529) <- None']
            def translate(self, post): return {'kk_body': ''}
        obj = svc.Reels.__new__(svc.Reels)
        obj.app = mock.Mock()
        obj.app.schedule_consent.return_value = {}
        obj.app.model_pair.return_value = (None, None)
        with mock.patch('studio.morning.MorningPicks', Fake):
            with self.assertRaises(ValueError) as cm:
                obj._translate_kk('текст')
        self.assertIn('overloaded_error', str(cm.exception))

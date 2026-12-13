import hashlib
import json
import re
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from studio.reels import render as render_mod
from studio.reels.render import CHROME, FFMPEG, FFPROBE, render
from studio.reels.templates import LABEL_TOP, CONTENT_TOP, atlas_html, split_phrases, style_for

HAVE_TOOLS = all(Path(p).exists() for p in (CHROME, FFMPEG, FFPROBE))

SERIES = {'title': 'Налог на роскошь', 'series': 'Налоговый кодекс под проверкой', 'cover': None}
STYLE = style_for('personal', SERIES)


def scene(type_, screen='', voice='Короткая фраза голоса для этой сцены ролика', **params):
    return {'type': type_, 'screen': screen, 'voice': voice, 'params': params}


SCRIPT5 = {'caption': 'Подпись', 'scenes': [
    scene('hook', 'Кто платит налог на роскошь?', 'Кто платит налог на роскошь?'),
    scene('number', 'Порог стоимости жилья', 'Порог стоимости жилья теперь двести двадцать девять миллионов тенге, '
          'и это меняет многое для владельцев квартир', value='229 млн', label='тенге — порог стоимости жилья'),
    scene('quote', 'Что сказано в кодексе', 'В кодексе прямо сказано, кто признаётся плательщиком этого налога '
          'с первого января', text='Плательщиками налога признаются физические лица, владеющие жильём '
          'стоимостью свыше порога', highlight=['свыше порога'], ref='Статья 249 НК РК'),
    scene('compare', 'Русский и казахский текст', 'Русский и казахский тексты нормы говорят о разном',
          ru='стоимостью свыше порога', kk='құны шектен асатын', highlight_ru=['свыше'],
          highlight_kk=['асатын'], ref='Статья 249'),
    scene('outro', 'Подробно — в посте', 'Подробный разбор — в посте в профиле'),
]}

LONG_QUOTE_SCRIPT = {'caption': '', 'scenes': [scene(
    'quote', 'Норма целиком', 'Читаем норму целиком',
    text=('Плательщиками налога на имущество признаются физические лица, имеющие на праве собственности '
          'объекты налогообложения, стоимость которых превышает установленный порог, а также лица, '
          'владеющие такими объектами на праве хозяйственного ведения или оперативного управления'),
    highlight=['превышает установленный порог'], ref='Статья 520 НК РК')]}


def quote_size(html):
    return int(re.search(r'class="quote"[^>]*font-size:(\d+)px', html).group(1))


def ffprobe(path):
    out = subprocess.run([FFPROBE, '-v', 'error', '-show_entries',
                          'stream=codec_name,codec_type,width,height,r_frame_rate,sample_rate',
                          '-of', 'json', str(path)], check=True, capture_output=True).stdout
    streams = json.loads(out)['streams']
    video = next(s for s in streams if s['codec_type'] == 'video')
    audio = next(s for s in streams if s['codec_type'] == 'audio')
    return {'width': video['width'], 'height': video['height'], 'r_frame_rate': video['r_frame_rate'],
            'codecs': {s['codec_name'] for s in streams}, 'sample_rate': audio['sample_rate']}


def frame_raw(path, at):
    return subprocess.run([FFMPEG, '-v', 'error', '-ss', str(at), '-i', str(path), '-frames:v', '1',
                           '-f', 'rawvideo', '-'], check=True, capture_output=True).stdout


def image_rgba(path):
    return subprocess.run([FFMPEG, '-v', 'error', '-i', str(path), '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'],
                          check=True, capture_output=True).stdout


def frame_md5(path, at):
    return hashlib.md5(frame_raw(path, at)).hexdigest()


def silent_wavs(folder, count, seconds=1.0):
    wavs = []
    for i in range(count):
        out = Path(folder) / f'scene-{i}.wav'
        subprocess.run([FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono',
                        '-t', str(seconds), '-c:a', 'pcm_s16le', str(out)], check=True)
        wavs.append(out)
    return wavs


class AtlasTests(unittest.TestCase):
    def test_long_quote_shrinks(self):
        html, layers = atlas_html(LONG_QUOTE_SCRIPT, [3.0], STYLE)
        self.assertRegex(html, r'font-size:\s*(4[4-9]|[5-9]\d)px')
        short, _ = atlas_html(SCRIPT5, [1.3] * 5, STYLE)
        self.assertLess(quote_size(html), quote_size(short))
        self.assertGreaterEqual(quote_size(html), 44)

    def test_text_that_never_fits_is_rejected(self):
        script = {'caption': '', 'scenes': [scene('hook'), scene('quote', '', text='слово ' * 400, ref='')]}
        with self.assertRaises(ValueError) as caught:
            atlas_html(script, [2.0, 2.0], STYLE)
        self.assertEqual(str(caught.exception), 'Слишком длинно: сцена 2')

    def test_subtitles_split_into_phrases(self):
        _, layers = atlas_html(SCRIPT5, [1.3] * 5, STYLE)
        subs = [l for l in layers if l['name'].startswith('sub-')]
        self.assertTrue(all(3 <= len(l['text'].split()) <= 6 for l in subs if len(l['text'].split()) > 2))
        for i, voice in enumerate(s['voice'] for s in SCRIPT5['scenes']):
            mine = [l for l in subs if l['scene'] == i]
            self.assertEqual(' '.join(l['text'] for l in mine).split(), voice.split())
            self.assertEqual([l['name'] for l in mine], [f'sub-{k}' for k in range(len(mine))])
            self.assertEqual(mine[0]['a'], 0)
            self.assertTrue(all(a['b'] == b['a'] for a, b in zip(mine, mine[1:])))
            self.assertAlmostEqual(mine[-1]['b'], 1.3)

    def test_phrases_prefer_punctuation(self):
        self.assertEqual(split_phrases('Порог вырос вдвое, а ставка осталась прежней на весь год'),
                         ['Порог вырос вдвое,', 'а ставка осталась прежней', 'на весь год'])
        self.assertEqual(split_phrases('Два слова'), ['Два слова'])
        self.assertEqual(split_phrases(''), [])

    def test_layers_per_scene_type(self):
        _, layers = atlas_html(SCRIPT5, [1.3] * 5, STYLE)
        names = {i: [l['name'] for l in layers if l['scene'] == i] for i in range(5)}
        for i in range(5):
            self.assertIn('bg', names[i])
            self.assertIn('text', names[i])
        self.assertEqual([n for n in names[1] if n.startswith('count-')], [f'count-{k}' for k in range(12)])
        self.assertIn('accent', names[2])
        self.assertIn('accent', names[3])
        self.assertNotIn('accent', names[0])
        counts = [l['text'] for l in layers if l['scene'] == 1 and l['name'].startswith('count-')]
        self.assertEqual((counts[0], counts[-1]), ('0 млн', '229 млн'))
        # слои не накладываются друг на друга в атласе (фон общий для всех сцен)
        spans = sorted({(l['y'], l['h']) for l in layers})
        self.assertTrue(all(a[0] + a[1] <= b[0] for a, b in zip(spans, spans[1:])))
        self.assertTrue(all(0 <= l['at'] and l['at'] + l['h'] <= 1920 for l in layers))

    def test_layers_inside_reels_safe_zone(self):
        long_scenes = LONG_QUOTE_SCRIPT['scenes'] + [scene(
            'calc', 'Считаем налог с квартиры дороже порога', 'Квартира за 300 млн: облагается 71 млн сверх порога, '
            'при ставке 1 процент налог — 710 тысяч, а за две квартиры вдвое больше',
            rows=[{'label': 'Сверх порога', 'a': '300 млн', 'op': '-', 'b': '229 млн', 'result': '71 млн'},
                  {'label': 'Налог по ставке', 'a': '71 млн', 'op': '%', 'b': '1', 'result': '710 тыс'},
                  {'label': 'Две квартиры', 'a': '710 тыс', 'op': '×', 'b': '2', 'result': '1 420 тыс'}])]
        for script in (SCRIPT5, {'caption': '', 'scenes': long_scenes}):
            for key in (None, 'paper', 'signal'):
                style = STYLE if key is None else style_for('pick', {'title': 'x', 'series': None, 'cover': key})
                html, layers = atlas_html(script, [3.0] * len(script['scenes']), style)
                for l in layers:
                    if l['name'] == 'bg':
                        self.assertEqual((l['at'], l['w'], l['h']), (0, 1080, 1920))
                        continue
                    self.assertLessEqual(l['w'], 940, l)
                    self.assertGreaterEqual(l['at'], 220, l)
                    self.assertLessEqual(l['at'] + l['h'], 1500, l)
                # текст сцены и субтитры не перекрываются
                for i in range(len(script['scenes'])):
                    text = [l for l in layers if l['scene'] == i and l['name'] in ('text', 'accent')
                            or l['scene'] == i and l['name'].startswith('count-')]
                    subs = [l for l in layers if l['scene'] == i and l['name'].startswith('sub-')]
                    if text and subs:
                        self.assertLessEqual(max(l['at'] + l['h'] for l in text), min(l['at'] for l in subs))
                # подпись серии или канала — в безопасной зоне над текстом
                self.assertIn(f'top: {LABEL_TOP}px', html)
                self.assertTrue(220 <= LABEL_TOP and LABEL_TOP + 40 <= CONTENT_TOP)

    def test_empty_kk_and_ref_not_drawn(self):
        script = {'caption': '', 'scenes': [scene('compare', 'Сравним', ru='свыше порога', kk='',
                                                  highlight_ru=['свыше'], highlight_kk=[], ref='')]}
        html, _ = atlas_html(script, [2.0], STYLE)
        self.assertNotIn('Қазақша', html)
        self.assertNotIn('class="ref"', html)
        self.assertIn('По-русски', html)

    def test_text_is_escaped(self):
        script = {'caption': '', 'scenes': [scene('hook', '<img src=x onerror=alert(1)>', 'а б в')]}
        html, _ = atlas_html(script, [2.0], STYLE)
        self.assertNotIn('<img', html)
        self.assertIn('&lt;img', html)

    def test_all_scene_types_build(self):
        script = {'caption': '', 'scenes': [
            scene('myth', 'Миф о налоге', myth='Платят все владельцы жилья', norm='Платят только владельцы дорогого жилья'),
            scene('calc', 'Считаем', rows=[{'label': 'Налог', 'a': '300 млн', 'op': '-', 'b': '229 млн', 'result': '71 млн'},
                                          {'label': 'Ставка', 'a': '71 млн', 'op': '%', 'b': '1', 'result': '0,71 млн'}]),
            scene('number', 'Ставка', value='15%', label='налога'),
        ]}
        html, layers = atlas_html(script, [2.0, 2.0, 2.0], STYLE)
        self.assertIn('Говорят', html)
        self.assertIn('В кодексе', html)
        self.assertIn('<b>71\xa0млн</b>', html)
        counts = [l['text'] for l in layers if l['scene'] == 2 and l['name'].startswith('count-')]
        self.assertEqual((counts[0], counts[-1]), ('0%', '15%'))


class StyleTests(unittest.TestCase):
    def test_series_style(self):
        s = style_for('personal', SERIES)
        self.assertEqual((s['bg'], s['fg'], s['accent']), ('#0e1a2b', '#ffffff', '#ff6a3d'))
        self.assertIn('Poster', s['font'])
        self.assertEqual(s['label'], 'Серия: Налоговый кодекс под проверкой')

    def test_series_prefix_not_doubled(self):
        for name in ('Серия: Налоговый кодекс', 'серия:Налоговый кодекс', ' СЕРИЯ :  Налоговый кодекс '):
            s = style_for('personal', {'title': 'x', 'series': name, 'cover': None})
            self.assertEqual(s['label'], 'Серия: Налоговый кодекс', name)

    def test_outro_shows_conclusion_and_small_line_without_series(self):
        text = 'Налоги считают по ставке.\nПодробный разбор — в посте\nСерия: Налоговый кодекс под проверкой'
        script = {'scenes': [{'type': 'outro', 'screen': text, 'voice': 'Налоги считают по ставке. Подробный разбор — в посте',
                              'params': {}}], 'caption': ''}
        html, layers = atlas_html(script, [2.0], STYLE)
        body = html.split('<body', 1)[1].replace('\xa0', ' ')
        self.assertEqual(body.count('Налоговый кодекс под проверкой'), 1, 'серия только в шапке')
        head = re.search(r'<div class="outro"[^>]*>(.*?)</div>', body).group(1)
        self.assertEqual(head, 'Налоги считают по ставке')
        small = re.search(r'<div class="label"[^>]*>(.*?)</div>', body).group(1)
        self.assertEqual(small, 'Подробный разбор — в посте')
        from studio.reels.templates import _outro_headline
        self.assertEqual(_outro_headline(STYLE, text, ''), 'Налоги считают по ставке')
        self.assertEqual(_outro_headline(STYLE, 'Вывод. Серия: Налоговый кодекс под проверкой. Подробный разбор — в посте.', ''), 'Вывод')

    def test_number_scene_has_no_headline(self):
        script = {'scenes': [{'type': 'number', 'screen': '600 тыс. тенге → около 35%', 'voice': 'Тридцать пять процентов.',
                              'params': {'value': '35%', 'label': 'налоговая нагрузка'}}], 'caption': ''}
        html, layers = atlas_html(script, [2.0], STYLE)
        self.assertNotIn('600 тыс', html)
        self.assertIn('35%', html)
        self.assertIn('налоговая нагрузка', html)

    def test_pick_styles(self):
        with mock.patch('studio.local_identity.local_identity', return_value={'brand_label': 'Канал'}):
            paper = style_for('pick', {'title': 'Заголовок', 'series': None, 'cover': 'paper'})
        self.assertEqual((paper['bg'], paper['label'], paper['layout']), ('#f4efe6', 'Канал', 'paper'))
        self.assertIn('PT Serif', paper['font'])
        signal = style_for('pick', {'title': 'Заголовок', 'series': None, 'cover': 'signal'})
        self.assertIn('Poster', signal['font'])
        guess = style_for('pick', {'title': 'Заголовок', 'series': None, 'cover': None})
        self.assertEqual(guess, style_for('pick', {'title': 'Заголовок', 'series': None, 'cover': None}))
        self.assertIn(guess['layout'], ('night', 'paper', 'signal', 'section', 'grid', 'split'))
        for key in ('night', 'paper', 'signal', 'section', 'grid', 'split'):
            atlas_html(SCRIPT5, [1.3] * 5, style_for('pick', {'title': 'x', 'series': None, 'cover': key}))


@unittest.skipUnless(HAVE_TOOLS, 'нет Chrome или ffmpeg')
class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.wavs = silent_wavs(cls.root, 5)
        cls.a = cls.root / 'a'
        cls.info = render(SCRIPT5, cls.wavs, [1.3] * 5, STYLE, cls.a, 'draft')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_renders_valid_reel(self):
        info = self.info
        self.assertEqual((info['video'], info['poster']), ('draft.mp4', 'draft-poster.jpg'))
        probe = ffprobe(self.a / 'draft.mp4')
        self.assertEqual((probe['width'], probe['height'], probe['r_frame_rate']), (1080, 1920, '30/1'))
        self.assertEqual(probe['codecs'], {'h264', 'aac'})
        self.assertEqual(probe['sample_rate'], '44100')
        self.assertAlmostEqual(info['duration'], 6.5, delta=0.3)
        self.assertTrue((self.a / 'draft-poster.jpg').stat().st_size > 10_000)
        self.assertEqual(sorted(p.name for p in self.a.iterdir()), ['draft-poster.jpg', 'draft.mp4'])

    def test_deterministic(self):
        b = self.root / 'b'
        render(SCRIPT5, self.wavs, [1.3] * 5, STYLE, b, 'draft')
        self.assertEqual(frame_md5(self.a / 'draft.mp4', 2.0), frame_md5(b / 'draft.mp4', 2.0))
        self.assertNotEqual(frame_md5(self.a / 'draft.mp4', 0.5), frame_md5(self.a / 'draft.mp4', 3.0))

    def test_tall_atlas_shot_in_pages(self):
        html, layers = atlas_html(SCRIPT5, [1.3] * 5, STYLE)
        height = max(l['y'] + l['h'] for l in layers)
        single, paged = self.root / 'single', self.root / 'paged'
        single.mkdir()
        paged.mkdir()
        render_mod.shoot(html, height, single / 'atlas.png')
        old = render_mod.PAGE
        render_mod.PAGE = 2500
        try:
            render_mod._shoot_atlas(html, height, paged)
            info = render(SCRIPT5, self.wavs, [1.3] * 5, STYLE, self.root / 'c', 'draft')
        finally:
            render_mod.PAGE = old
        self.assertTrue((paged / 'page-4.png').exists())
        self.assertAlmostEqual(info['duration'], 6.5, delta=0.3)
        # Склейка страниц даёт тот же атлас; сглаживание краёв на больших координатах может
        # отличаться на единицы яркости в отдельных точках.
        a, b = image_rgba(single / 'atlas.png'), image_rgba(paged / 'atlas.png')
        self.assertEqual(len(a), len(b))
        diff = []
        for k in range(0, len(a), 65536):
            if a[k:k + 65536] != b[k:k + 65536]:
                diff += [abs(x - y) for x, y in zip(a[k:k + 65536], b[k:k + 65536]) if x != y]
        self.assertLess(len(diff), 1000)
        self.assertLessEqual(max(diff, default=0), 32)

    def test_bad_name_rejected(self):
        with self.assertRaises(ValueError):
            render(SCRIPT5, self.wavs, [1.3] * 5, STYLE, self.root / 'd', '../x')


class RenderGuardTests(unittest.TestCase):
    def test_timeout_kills_helper_processes(self):
        import os
        import time
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / 'pid'
            with self.assertRaises(render_mod.RenderError):
                render_mod._run(['/bin/sh', '-c', f'sleep 60 & echo $! > {pidfile}; wait'], 1)
            pid = int(pidfile.read_text())
            for _ in range(50):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            else:
                os.kill(pid, 9)
                self.fail('помощник пережил таймаут')

    def _mocked_render(self, durations, wav_seconds, reel_seconds):
        from unittest.mock import patch
        seen = {}

        def fake_atlas(script, durs, style):
            seen['atlas'] = list(durs)
            return '<html></html>', [{'y': 0, 'h': 10}]

        def fake_compose(atlas, layers, durs, wavs, out):
            seen['compose'] = list(durs)
            Path(out).write_bytes(b'v')
            return reel_seconds

        def fake_run(args, timeout):
            seen['run'] = args
            Path(args[-1]).write_bytes(b'p')

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(render_mod, 'atlas_html', fake_atlas), patch.object(render_mod, '_shoot_atlas', lambda *a: Path(tmp) / 'a.png'), \
                patch.object(render_mod, 'compose', fake_compose), patch.object(render_mod, '_run', fake_run), \
                patch.object(render_mod, 'duration', lambda p: wav_seconds):
            seen['info'] = render(SCRIPT5, [Path('x.wav')] * len(durations), durations, STYLE, Path(tmp) / 'f', 'draft')
        return seen

    def test_scene_extended_to_wav_length(self):
        info = self._mocked_render([1.3, 1.3], 2.0, 3.0)['info']
        self.assertEqual(info['durations'], [2.0, 2.0])                       # в built уходят итоговые длительности
        seen = self._mocked_render([1.3, 1.3], 2.0, 3.0)
        self.assertEqual(seen['atlas'], [2.0, 2.0])
        self.assertEqual(seen['compose'], [2.0, 2.0])
        seen = self._mocked_render([1.3, 3.0], 2.0, 3.0)
        self.assertEqual(seen['compose'], [2.0, 3.0])

    def test_poster_time_for_short_reel(self):
        self.assertIn('0.500', self._mocked_render([1.3], 1.0, 6.5)['run'])
        run = self._mocked_render([0.3], 0.1, 0.4)['run']
        self.assertEqual(run[run.index('-ss') + 1], '0.200')


if __name__ == '__main__':
    unittest.main()


class MasteringTests(unittest.TestCase):
    """Мастеринг всего трека: громкость -14 LUFS, два прохода у чистовой сборки."""

    @staticmethod
    def make_quiet(path, seconds=6):
        import subprocess
        subprocess.run([render_mod.FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        f'anoisesrc=d={seconds}:c=pink:r=44100:a=0.02,lowpass=f=3000', '-ac', '1', '-c:a', 'pcm_s16le', str(path)], check=True)

    @staticmethod
    def lufs(path):
        import re
        import subprocess
        done = subprocess.run([render_mod.FFMPEG, '-hide_banner', '-nostats', '-i', str(path), '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                              capture_output=True, text=True)
        return float(re.search(r'Integrated loudness:\s+I:\s+(-?[\d.]+) LUFS', done.stderr).group(1)), \
            float(re.search(r'Peak:\s+(-?[\d.]+) dBFS', done.stderr).group(1))

    def test_two_pass_reaches_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / 'a.wav', Path(tmp) / 'b.wav'
            self.make_quiet(src)
            self.assertLess(self.lufs(src)[0], -30)
            seen = []
            real = render_mod._run
            render_mod._run = lambda args, t: seen.append(args) or real(args, t)
            try:
                render_mod.master_audio(src, out)
            finally:
                render_mod._run = real
            loud, peak = self.lufs(out)
            self.assertAlmostEqual(loud, -14.0, delta=1.0)
            self.assertLessEqual(peak, -1.0)
            self.assertEqual(len(seen), 2)
            first, second = seen[0][seen[0].index('-af') + 1], seen[1][seen[1].index('-af') + 1]
            self.assertIn('highpass=f=80', first)
            self.assertIn('acompressor', first)
            self.assertIn('equalizer=f=3500', first)
            self.assertIn('print_format=json', first)
            self.assertIn('measured_I=', second)
            self.assertIn('linear=true', second)
            self.assertIn('I=-14', second)

    def test_draft_is_single_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / 'a.wav', Path(tmp) / 'b.wav'
            self.make_quiet(src, 4)
            seen = []
            real = render_mod._run
            render_mod._run = lambda args, t: seen.append(args) or real(args, t)
            try:
                render_mod.master_audio(src, out, draft=True)
            finally:
                render_mod._run = real
            self.assertEqual(len(seen), 1)
            self.assertGreater(self.lufs(out)[0], -20)

    def test_voice_track_has_lead_in_and_scene_lengths(self):
        with tempfile.TemporaryDirectory() as tmp:
            wavs = []
            for i in range(2):
                w = Path(tmp) / f'{i}.wav'
                self.make_quiet(w, 1)
                wavs.append(w)
            out = Path(tmp) / 'v.wav'
            render_mod.voice_track(wavs, [0, 60, 150], out)        # 2 с и 3 с при 30 кадрах/с
            self.assertAlmostEqual(render_mod.duration(out), 5.0, delta=0.03)
            import subprocess
            head = subprocess.run([render_mod.FFMPEG, '-hide_banner', '-nostats', '-t', '0.12', '-i', str(out), '-af', 'volumedetect', '-f', 'null', '-'],
                                  capture_output=True, text=True).stderr
            self.assertLess(float(re.search(r'max_volume: (-?[\d.]+) dB', head).group(1)), -80)      # первые 0,12 с — тишина (вдох 0,15 с)

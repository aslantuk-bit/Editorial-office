"""Оформления Reels «Мультик» и «Кинетика»: атлас, слои в безопасной зоне, граф ffmpeg, сборка."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio.reels import render as render_mod
from studio.reels import looks as looks_mod
from studio.reels.looks import ASSETS, LOOKS, POSES, SCHEMES
from studio.reels.render import CHROME, FFMPEG, FFPROBE, compose, render
from studio.reels.templates import atlas_html
from tests.test_reels_render import (HAVE_TOOLS, LONG_QUOTE_SCRIPT, SCRIPT5, STYLE, ffprobe, frame_md5, scene,
                                     silent_wavs)

NEW = ('cartoon', 'kinetic')
MORE = {'caption': '', 'scenes': SCRIPT5['scenes'] + [
    scene('myth', 'Миф', 'Говорят, налог платят все', myth='Налог платят все', norm='Платят владельцы дорогого жилья'),
    scene('calc', 'Считаем', 'Считаем налог с квартиры за триста миллионов',
          rows=[{'label': 'Сверх порога', 'a': '300 млн', 'op': '-', 'b': '229 млн', 'result': '71 млн'}])]}


def styled(look):
    return {**STYLE, 'look': look}


class LooksAtlasTests(unittest.TestCase):
    def test_static_style_is_unchanged_by_look_key(self):
        self.assertEqual(atlas_html(SCRIPT5, [2.0] * 5, STYLE), atlas_html(SCRIPT5, [2.0] * 5, {**STYLE, 'look': 'static'}))
        self.assertEqual(LOOKS, ('static', 'cartoon', 'kinetic'))

    def test_atlas_is_deterministic(self):
        for look in NEW:
            self.assertEqual(atlas_html(MORE, [2.5] * 7, styled(look)), atlas_html(MORE, [2.5] * 7, styled(look)))
            self.assertNotEqual(atlas_html(MORE, [2.5] * 7, styled(look))[0], atlas_html(MORE, [2.5] * 7, STYLE)[0])

    def test_layers_present_for_every_scene_type(self):
        for look in NEW:
            _, layers = atlas_html(MORE, [2.5] * 7, styled(look))
            for i in range(7):
                names = [l['name'] for l in layers if l['scene'] == i]
                self.assertIn('bg', names)
                self.assertIn('text', names)
                self.assertTrue(any(n.startswith('sub-') for n in names))
            names1 = [l['name'] for l in layers if l['scene'] == 1]
            self.assertEqual([n for n in names1 if n.startswith('count-')], [f'count-{k}' for k in range(12)])
            for i in (2, 3):
                self.assertIn('accent', [l['name'] for l in layers if l['scene'] == i])
            if look == 'cartoon':
                for i in range(7):
                    mine = {l['name']: l for l in layers if l['scene'] == i}
                    self.assertTrue({'bg', 'shade', 'pose'} <= set(mine))
                    self.assertTrue((ASSETS / mine['pose']['file']).is_file() and (ASSETS / mine['bg']['file']).is_file())
            else:
                self.assertIn('bar', [l['name'] for l in layers if l['scene'] == 0])

    def test_presenter_pose_and_background_follow_scene_type(self):
        _, layers = atlas_html(MORE, [2.5] * 7, styled('cartoon'))
        poses = [next(l for l in layers if l['scene'] == i and l['name'] == 'pose') for i in range(7)]
        bgs = [next(l for l in layers if l['scene'] == i and l['name'] == 'bg')['file'] for i in range(7)]
        self.assertEqual([p['pose'] for p in poses], [POSES[s['type']] for s in MORE['scenes']])
        self.assertEqual(POSES, {'hook': 'wave', 'number': 'wow', 'quote': 'read', 'compare': 'explain', 'myth': 'doubt',
                                 'calc': 'calc', 'outro': 'thumbs'})
        self.assertEqual(bgs[0], 'bg-city.png')
        self.assertEqual(bgs[1], 'bg-office.png')
        self.assertTrue(all(p['enter'] for p in poses[:1]))
        again = {'caption': '', 'scenes': [scene('hook', 'А', 'Раз два'), scene('hook', 'Б', 'Три четыре'), scene('quote', 'В', 'Пять', text='ц')]}
        _, layers = atlas_html(again, [2.0] * 3, styled('cartoon'))
        enter = [l['enter'] for l in layers if l['name'] == 'pose']
        self.assertEqual(enter, [True, False, True])           # поза въезжает, только если сменилась

    def test_layers_inside_safe_zone_and_text_does_not_touch_subs_or_mascot(self):
        long_script = {'caption': '', 'scenes': LONG_QUOTE_SCRIPT['scenes'] + MORE['scenes']}
        for look in NEW:
            for script in (MORE, long_script):
                _, layers = atlas_html(script, [3.0] * len(script['scenes']), styled(look))
                for l in layers:
                    if l.get('deco'):
                        continue
                    if l['name'] == 'pose':       # иллюстрация: голова в безопасной зоне, тело и ноги могут уходить вниз и вправо
                        x0, y0, x1, y1 = l['face']
                        self.assertTrue(y0 >= 220 and y1 <= 1500 and (x0 + x1) / 2 <= 940, l)
                        continue
                    self.assertLessEqual(l['w'], 940, l)
                    self.assertGreaterEqual(l['at'], 220, l)
                    self.assertLessEqual(l['at'] + l['h'], 1500, l)
                for i in range(len(script['scenes'])):
                    mine = [l for l in layers if l['scene'] == i]
                    text = [l for l in mine if l['name'] in ('text', 'accent', 'bar') or l['name'].startswith('count-')]
                    below = [l for l in mine if l['name'].startswith('sub-') or l['name'] == 'pose']
                    if text and below:
                        self.assertLessEqual(max(l['at'] + l['h'] for l in text), min(l['at'] for l in below), (look, i))
                    pose = [l for l in mine if l['name'] == 'pose']
                    subs = [l for l in mine if l['name'].startswith('sub-')]
                    if pose and subs:          # субтитры слева от ведущего, не заходят на его рисунок
                        self.assertLessEqual(max(l['w'] for l in subs), pose[0]['ax'])

    def test_kinetic_background_alternates_between_scene_colours(self):
        html, layers = atlas_html(MORE, [2.5] * 7, styled('kinetic'))
        ys = [next(l['y'] for l in layers if l['scene'] == i and l['name'] == 'bg') for i in range(7)]
        self.assertTrue(all(a != b for a, b in zip(ys, ys[1:])))
        self.assertEqual(len(set(ys)), len(SCHEMES))
        self.assertEqual(ys[0], ys[3])

    def test_scenes_at_check_limits_fit_in_every_look(self):
        w = 'Плательщиками налога признаются физические лица владеющие '
        worst = [scene('quote', 'Норма', 'г', text=(w * 10)[:235], ref='Статья 520 НК РК'),
                 scene('compare', 'Сравним', 'г', ru=(w * 5)[:95], kk=(w * 5)[:95], ref='Статья 1'),
                 scene('myth', 'Миф', 'г', myth=(w * 5)[:85], norm=(w * 5)[:85]),
                 scene('hook', (w * 2)[:60], 'г')]
        for look in NEW:
            atlas_html({'caption': '', 'scenes': worst}, [3.0] * 4, styled(look))

    def test_too_long_text_is_rejected(self):
        script = {'caption': '', 'scenes': [scene('quote', '', text='слово ' * 400, ref='')]}
        for look in NEW:
            with self.assertRaises(ValueError) as caught:
                atlas_html(script, [2.0], styled(look))
            self.assertEqual(str(caught.exception), 'Слишком длинно: сцена 1')

    def test_text_is_escaped(self):
        script = {'caption': '', 'scenes': [scene('hook', '<img src=x onerror=alert(1)>', 'а б в')]}
        for look in NEW:
            html, _ = atlas_html(script, [2.0], styled(look))
            self.assertNotIn('<img', html)


def graph_of(look, script=MORE):
    """Граф фильтров compose без запуска ffmpeg."""
    durations = [2.5] * len(script['scenes'])
    _, layers = atlas_html(script, durations, styled(look))
    seen = []

    def fake_run(args, timeout):
        seen.append(args)
        return mock.Mock(stderr=b'{"input_i":"-20","input_tp":"-3","input_lra":"3","input_thresh":"-30","target_offset":"0"}')
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(render_mod, '_run', fake_run), \
            mock.patch.object(render_mod, 'duration', lambda p: 1.0):
        tmp = Path(tmp)
        compose(tmp / 'a.png', layers, durations, [tmp / f'{i}.wav' for i in range(len(durations))], tmp / 'o.mp4', look=look)
    return next(a[a.index('-filter_complex') + 1] for a in seen if '-filter_complex' in a and 'overlay' in a[a.index('-filter_complex') + 1])


class LooksGraphTests(unittest.TestCase):
    def test_graph_is_deterministic_and_look_specific(self):
        for look in NEW:
            self.assertEqual(graph_of(look), graph_of(look))
        cartoon, kinetic = graph_of('cartoon'), graph_of('kinetic')
        self.assertIn('transition=fade', cartoon)
        self.assertNotIn('circleopen', cartoon)
        self.assertIn('sin(2*PI*(t+', cartoon)         # дыхание ведущего
        self.assertIn('sin(2*PI*1.8*t)', cartoon)      # кивок, пока звучит голос
        self.assertIn('gblur', cartoon)                # фон смягчён
        self.assertIn('transition=wipeleft', kinetic)
        self.assertNotIn('sin(', kinetic)
        self.assertNotIn('random', cartoon + kinetic)

    def test_nod_only_while_voice_plays(self):
        g = graph_of('cartoon', {'caption': '', 'scenes': [scene('hook', 'Раз', 'Раз два три четыре')]})
        self.assertIn('*(min(1,max(0,(t-0', g)
        silent = graph_of('cartoon', {'caption': '', 'scenes': [scene('hook', 'Раз', '')]})
        self.assertIn('*(0)*sin(2*PI*1.8*t)', silent)

    def test_illustrations_are_separate_ffmpeg_inputs_only_for_presenter(self):
        _, layers = atlas_html(SCRIPT5, [2.0] * 5, styled('cartoon'))
        seen = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(render_mod, '_run', lambda a, t: (seen.append(a), mock.Mock(stderr=b'{"input_i":"-20","input_tp":"-3","input_lra":"3","input_thresh":"-30","target_offset":"0"}'))[1]), \
                mock.patch.object(render_mod, 'duration', lambda p: 1.0):
            tmp = Path(tmp)
            compose(tmp / 'a.png', layers, [2.0] * 5, [tmp / f'{i}.wav' for i in range(5)], tmp / 'o.mp4', look='cartoon')
        args = next(a for a in seen if '-filter_complex' in a and 'overlay' in a[a.index('-filter_complex') + 1])
        for name in ('bg-city.png', 'bg-office.png', 'wave.png', 'wow.png', 'read.png', 'explain.png', 'thumbs.png'):
            self.assertIn(str(ASSETS / name), args)
        self.assertNotIn(str(ASSETS / 'doubt.png'), args)


@unittest.skipUnless(HAVE_TOOLS, 'нужны Chrome и ffmpeg')
class LooksRenderTests(unittest.TestCase):
    def test_video_for_each_look(self):
        for look in NEW:
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                wavs = silent_wavs(tmp, 5, 1.2)
                made = render(SCRIPT5, wavs, [1.2] * 5, styled(look), tmp, 'draft')
                info = ffprobe(tmp / made['video'])
                self.assertEqual((info['width'], info['height'], info['r_frame_rate']), (1080, 1920, '30/1'))
                self.assertTrue((tmp / made['poster']).is_file())
                self.assertEqual(frame_md5(tmp / made['video'], 0.9), frame_md5(tmp / made['video'], 0.9))

    def test_presenter_breathes_between_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            made = render(SCRIPT5, silent_wavs(tmp, 5, 1.5), [1.5] * 5, styled('cartoon'), tmp, 'draft')
            self.assertNotEqual(frame_md5(tmp / made['video'], 0.9), frame_md5(tmp / made['video'], 1.4))


if __name__ == '__main__':
    unittest.main()

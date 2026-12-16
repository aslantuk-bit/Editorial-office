import tempfile
import unittest
from pathlib import Path

from studio.reels import voice as voice_mod
from studio.reels.voice import DraftVoice, ElevenLabsVoice, SileroVoice, silero_health, AppleVoice, apple_voices, valid_speed, speakable, choose_voices, PAUSE, duration, voice_scenes

HAVE_TOOLS = all(Path(p).exists() for p in (voice_mod.SAY, voice_mod.FFMPEG, voice_mod.FFPROBE))


class FakeVoice:
    def __init__(self, seconds=1.0):
        self.seconds = seconds
        self.texts = []

    def synth(self, text, out):
        self.texts.append(text)
        return self.seconds


def script(*voices):
    return {'scenes': [{'type': 'hook', 'screen': 's', 'voice': v, 'params': {}} for v in voices], 'caption': ''}


class VoiceTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_TOOLS, 'нет say/ffmpeg')
    def test_draft_voice_writes_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'a.wav'
            seconds = DraftVoice().synth('Проверка', out)
            self.assertTrue(out.exists())
            self.assertTrue(0.2 <= seconds <= 3, seconds)
            self.assertAlmostEqual(duration(out), seconds, places=2)
            self.assertEqual(list(Path(tmp).iterdir()), [out])

    def test_empty_text_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ('', '  \n'):
                with self.assertRaisesRegex(ValueError, 'Нет текста для озвучки'):
                    DraftVoice().synth(text, Path(tmp) / 'a.wav')

    def test_scene_durations_add_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = voice_scenes(script('Раз', 'Два'), FakeVoice(1.0), Path(tmp))
        from studio.reels.voice import LEAD
        self.assertEqual(result, [1.0 + LEAD + PAUSE, 1.0])      # вдох перед хуком, пауза после речи, после последней сцены тишины нет
        self.assertEqual((PAUSE, LEAD), (0.25, 0.15))

    def test_voice_text_is_passed_verbatim(self):
        fake = FakeVoice()
        with tempfile.TemporaryDirectory() as tmp:
            voice_scenes(script(' Раз, два. ', 'Три'), fake, Path(tmp))
        self.assertEqual(fake.texts, [' Раз, два. ', 'Три'])

    def test_scene_files_named_by_index(self):
        class Rec(FakeVoice):
            def synth(self, text, out):
                self.texts.append(out.name)
                return 1.0
        fake = Rec()
        with tempfile.TemporaryDirectory() as tmp:
            voice_scenes(script('a', 'b'), fake, Path(tmp))
        self.assertEqual(fake.texts, ['scene-0.wav', 'scene-1.wav'])


class Counting(FakeVoice):
    def __init__(self, key='say:a', seconds=1.0):
        super().__init__(seconds)
        self.cache_key = key

    def synth(self, text, out):
        self.texts.append(text)
        Path(out).write_bytes(('WAV:' + text).encode())
        return self.seconds + len(text) / 10


class VoiceCacheTests(unittest.TestCase):
    def test_unchanged_scenes_not_resynthesised(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, cache = Path(tmp) / 'voice', Path(tmp) / 'cache'
            first = Counting()
            d1 = voice_scenes(script('Раз', 'Два', 'Три'), first, out, cache)
            self.assertEqual(first.texts, ['Раз', 'Два', 'Три'])
            again = Counting()
            d2 = voice_scenes(script('Раз', 'Двое', 'Три'), again, out, cache)
            self.assertEqual(again.texts, ['Двое'])                       # только изменённая сцена
            self.assertEqual((d2[0], d2[2]), (d1[0], d1[2]))
            self.assertEqual((out / 'scene-0.wav').read_bytes(), 'WAV:Раз'.encode())
            self.assertEqual((out / 'scene-1.wav').read_bytes(), 'WAV:Двое'.encode())
            other = Counting('say:b')                                   # другой голос — всё заново
            voice_scenes(script('Раз', 'Двое', 'Три'), other, out, cache)
            self.assertEqual(other.texts, ['Раз', 'Двое', 'Три'])
            self.assertEqual(len(list(cache.glob('*.wav'))), 3)            # записи голоса A старше сборки голоса B убраны
            self.assertEqual(len(list(cache.glob('*.json'))), 3)
            same = Counting('say:b')
            voice_scenes(script('Раз', 'Двое', 'Три'), same, out, cache)
            self.assertEqual(same.texts, [])                               # свои записи на месте

    def test_other_engine_entry_newer_than_build_survives(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            out, cache = Path(tmp) / 'voice', Path(tmp) / 'cache'
            voice_scenes(script('Раз'), Counting('say:a'), out, cache)
            future = [p for p in cache.iterdir()]
            for p in future:
                os.utime(p, (4102444800, 4102444800))                      # «записана позже начала сборки»
            voice_scenes(script('Раз'), Counting('say:b'), out, cache)
            self.assertEqual(len(list(cache.glob('*.wav'))), 2)

    def test_draft_build_never_evicts_neural_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, cache = Path(tmp) / 'voice', Path(tmp) / 'cache'
            voice_scenes(script('Раз'), Counting('elevenlabs:m:v1'), out, cache)
            voice_scenes(script('Раз'), Counting('say:Milena'), out, cache)
            self.assertEqual(len(list(cache.glob('*.wav'))), 2)
            voice_scenes(script('Раз'), Counting('elevenlabs:m:v2'), out, cache)      # тот же класс голоса: старый v1 убран
            self.assertEqual(len(list(cache.glob('*.wav'))), 2)
            again = Counting('say:Milena')
            voice_scenes(script('Раз'), again, out, cache)
            self.assertEqual(again.texts, [])                                          # черновой не стёрт чистовой сборкой

    def test_missing_scene_keys_are_value_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ({'scenes': [{'screen': 'а'}]}, {}, {'scenes': [{'voice': None}]}, {'scenes': [5]}):
                with self.assertRaises(ValueError, msg=bad):
                    voice_scenes(bad, FakeVoice(), Path(tmp) / 'v')

    def test_failed_scene_keeps_earlier_cached(self):
        class Flaky(Counting):
            def synth(self, text, out):
                if text == 'Три':
                    raise ValueError('Голос не получился (HTTP 429)')
                return super().synth(text, out)
        with tempfile.TemporaryDirectory() as tmp:
            out, cache = Path(tmp) / 'voice', Path(tmp) / 'cache'
            with self.assertRaises(ValueError):
                voice_scenes(script('Раз', 'Два', 'Три'), Flaky(), out, cache)
            ok = Counting()
            voice_scenes(script('Раз', 'Два', 'Три'), ok, out, cache)
            self.assertEqual(ok.texts, ['Три'])

    def test_engines_have_distinct_cache_keys(self):
        self.assertTrue(DraftVoice().cache_key)
        a, b = ElevenLabsVoice('k', 'v1').cache_key, ElevenLabsVoice('k2', 'v2').cache_key
        self.assertNotEqual(a, b)
        self.assertNotIn('k2', b)


class ElevenLabsTests(unittest.TestCase):
    def test_elevenlabs_request_shape(self):
        import json
        seen = []

        def transport(method, path, headers, body):
            seen.append((method, path, headers, body))
            return 200, b'mp3'
        v = ElevenLabsVoice('KEY-1', 'abc123', transport)
        self.assertEqual(v.speak('Привет, мир'), b'mp3')
        method, path, headers, body = seen[0]
        self.assertEqual((method, path), ('POST', '/v1/text-to-speech/abc123?output_format=mp3_44100_128'))
        self.assertEqual(headers['xi-api-key'], 'KEY-1')
        self.assertEqual(json.loads(body), {'text': 'Привет, мир', 'model_id': 'eleven_multilingual_v2'})

    @unittest.skipUnless(HAVE_TOOLS, 'нет ffmpeg')
    def test_synth_converts_to_wav(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / 'a.mp3'
            subprocess.run([voice_mod.FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'sine=duration=0.5',
                            '-c:a', 'libmp3lame', str(mp3)], check=True)
            data = mp3.read_bytes()
            out = Path(tmp) / 'out.wav'
            seconds = ElevenLabsVoice('K', 'v1', lambda *a: (200, data)).synth('Текст', out)
            self.assertTrue(0.3 <= seconds <= 1.0, seconds)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['a.mp3', 'out.wav'])

    def test_missing_parent_folder_is_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'nope' / 'a.wav'
            with self.assertRaises(ValueError):
                DraftVoice().synth('Раз', out)
            with self.assertRaises(ValueError):
                ElevenLabsVoice('K', 'v1', lambda *a: (200, b'x')).synth('Раз', out)

    def test_failed_ffmpeg_leaves_no_partial_wav(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'a.wav'

            def fake_run(args):
                if args[0] == voice_mod.FFMPEG:
                    out.write_bytes(b'RIFF-partial')
                    raise ValueError(voice_mod.FAIL)
                return None
            with patch.object(voice_mod, '_run', fake_run):
                for v in (DraftVoice(), ElevenLabsVoice('K', 'v1', lambda *a: (200, b'mp3'))):
                    with self.assertRaises(ValueError):
                        v.synth('Раз', out)
                    self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_http_error_has_code_only(self):
        v = ElevenLabsVoice('SECRET-KEY', 'v1', lambda *a: (401, b'bad key SECRET-KEY'))
        with self.assertRaises(ValueError) as cm:
            v.speak('x')
        self.assertEqual(str(cm.exception), 'Голос не получился (HTTP 401)')

    def test_transport_crash_is_generic(self):
        def boom(*a):
            raise OSError('SECRET-KEY unreachable')
        with self.assertRaises(ValueError) as cm:
            ElevenLabsVoice('SECRET-KEY', 'v1', boom).speak('x')
        self.assertEqual(str(cm.exception), 'Голос не получился')

    def test_choose_voices_russian_first_then_multilingual(self):
        raw = [{'voice_id': 'a', 'name': 'A', 'labels': {'language': 'en'}},
               {'voice_id': 'b', 'name': 'B', 'labels': {'language': 'multilingual'}},
               {'voice_id': 'c', 'name': 'C', 'verified_languages': [{'language': 'ru'}]},
               {'voice_id': '../d', 'name': 'D', 'labels': {'language': 'ru'}}]
        self.assertEqual([v['id'] for v in choose_voices(raw)], ['c', 'b'])


if __name__ == '__main__':
    unittest.main()


def _wav():
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b'\x00\x00' * 12000)
    return buf.getvalue()


class SileroTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def transport(self, method, path, body=None, timeout=60):
        self.calls.append((method, path, body))
        return self.reply

    def test_cache_key_and_family(self):
        self.assertEqual(SileroVoice('baya', transport=self.transport).cache_key, 'silero:v5:baya')
        from studio.reels.voice import _family
        self.assertEqual(_family('silero:v5:baya'), 'silero')
        with self.assertRaises(ValueError):
            SileroVoice('nope', transport=self.transport)

    @unittest.skipUnless(HAVE_TOOLS, 'нет ffmpeg')
    def test_request_and_wav_conversion(self):
        self.reply = (200, _wav())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'a.wav'
            seconds = SileroVoice('xenia', transport=self.transport).synth('Привет, мир', out)
            self.assertAlmostEqual(seconds, 0.5, places=1)
            self.assertEqual(list(Path(tmp).iterdir()), [out])
            self.assertEqual(out.read_bytes()[24:28], (44100).to_bytes(4, 'little'))
        self.assertEqual(self.calls, [('POST', '/tts?voice=xenia', 'Привет, мир'.encode())])


    def test_errors_mapped_without_body(self):
        msg = 'Голос Silero не ответил — проверьте, что служба голоса запущена'
        for reply in ((500, b'secret trace'), (200, b''), None):
            self.reply = reply
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError) as e:
                    SileroVoice('xenia', transport=self.transport).synth('Раз', Path(tmp) / 'a.wav')
                self.assertEqual(str(e.exception), msg)
        with self.assertRaisesRegex(ValueError, 'Нет текста'):
            SileroVoice('xenia', transport=self.transport).speak(' ')

    def test_health(self):
        self.reply = (200, b'{"ok": true, "voice": "x", "voices": ["xenia", "evil"]}')
        self.assertEqual(silero_health(self.transport), {'ok': True, 'voices': ['xenia']})
        self.reply = (500, b'')
        self.assertFalse(silero_health(self.transport)['ok'])
        self.reply = None
        self.assertFalse(silero_health(self.transport)['ok'])


class SileroCacheTests(unittest.TestCase):
    def test_silero_never_evicts_other_families(self):
        import json
        import os

        class Sil(FakeVoice):
            cache_key = 'silero:v5:xenia'

            def synth(self, text, out):
                Path(out).write_bytes(b'RIFF')
                return 1.0
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / 'c'
            cache.mkdir()
            for name, engine in (('a', 'elevenlabs:m:v'), ('b', 'say:Milena:185:44100'), ('c', 'silero:v5:aidar')):
                (cache / f'{name}.wav').write_bytes(b'x')
                (cache / f'{name}.json').write_text(json.dumps({'engine': engine, 'seconds': 1}))
                os.utime(cache / f'{name}.json', (1, 1))
            voice_scenes(script('Раз'), Sil(), Path(tmp) / 'f', cache)
            left = {p.stem for p in cache.glob('*.json')}
            self.assertIn('a', left)
            self.assertIn('b', left)
            self.assertNotIn('c', left)       # старый голос того же семейства убирается


class AppleSpeedTests(unittest.TestCase):
    RAW = ('Milena              ru_RU    # Здравствуйте! Меня зовут Милена.\n'
           'Milena (Enhanced)   ru_RU    # Здравствуйте!\n'
           'Yuri                ru_RU    # Здравствуйте!\n'
           'Alex                en_US    # Hello\n')

    def test_apple_list_skips_compact_milena_and_other_languages(self):
        self.assertEqual([v['name'] for v in apple_voices(self.RAW)], ['Milena (Enhanced)', 'Yuri'])
        self.assertEqual(apple_voices(self.RAW)[0]['id'], 'milena_enhanced')
        self.assertEqual(apple_voices('Milena   ru_RU   # x\n'), [])

    def test_apple_voice_rules_and_command(self):
        for bad in ('Milena', '', '-v'):
            with self.assertRaises(ValueError):
                AppleVoice(bad)
        v = AppleVoice('Yuri')
        self.assertEqual(v.cache_key, 'apple:Yuri')
        v.speed = 0.9
        self.assertEqual(v.cache_key, 'apple:Yuri:s0.90')
        seen = []
        real = voice_mod._run
        voice_mod._run = lambda args: seen.append(args) or type('R', (), {'stdout': b'1.5'})()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                v.synth('Раз', Path(tmp) / 'a.wav')
        finally:
            voice_mod._run = real
        say, ff = seen[0], seen[1]
        self.assertEqual(say[:3], [voice_mod.SAY, '-v', 'Yuri'])
        self.assertIn('atempo=0.90', ff[ff.index('-af') + 1])
        self.assertEqual(ff[ff.index('-ar') + 1], '44100')

    def test_valid_speed(self):
        for ok in (0.75, 1, 1.0, 1.05, 1.5):
            valid_speed(ok)
        for bad in (0.7, 1.55, 1.03, '1', None, True):
            with self.assertRaises(ValueError):
                valid_speed(bad)

    @unittest.skipUnless(HAVE_TOOLS, 'нет ffmpeg')
    def test_atempo_shortens_audio_pitch_kept_by_filter(self):
        calls = []
        wav = _wav()
        with tempfile.TemporaryDirectory() as tmp:
            res = {}
            for sp in (1.0, 1.5):
                v = SileroVoice('xenia', transport=lambda m, p, b=None, t=60: (200, wav))
                v.speed = sp
                res[sp] = v.synth('Раз', Path(tmp) / f'{sp}.wav')
        self.assertAlmostEqual(res[1.5], res[1.0] / 1.5, delta=0.03)


class SileroLongTextTests(unittest.TestCase):
    def test_long_text_is_split_and_joined_not_cut(self):
        import io
        import wave
        texts = []

        def transport(method, path, body=None, timeout=60):
            texts.append(body.decode())
            return 200, _wav()
        sentence = 'Это одно длинное предложение для проверки озвучки. '
        full = sentence * 200                       # около 10 000 знаков
        audio = SileroVoice('xenia', transport=transport).speak(full)
        self.assertGreater(len(texts), 2)
        self.assertTrue(all(len(t) <= 4000 for t in texts))
        self.assertEqual(' '.join(texts).split(), full.split())     # ни одного слова не потеряно
        with wave.open(io.BytesIO(audio)) as w:
            self.assertEqual(w.getnframes(), 12000 * len(texts))

    def test_single_word_longer_than_limit_is_still_split(self):
        from studio.reels.voice import split_text
        parts = split_text('а' * 9000, 4000)
        self.assertEqual((len(parts), ''.join(parts)), (3, 'а' * 9000))

    def test_old_server_404(self):
        v = SileroVoice('xenia', transport=lambda m, p, b=None, t=60: (404, b'not found'))
        with self.assertRaisesRegex(ValueError, 'Служба голоса устарела — перезапустите её'):
            v.speak('Раз')


class SpeakableTests(unittest.TestCase):
    def test_abbreviations_expanded_digits_kept(self):
        cases = {'600 тыс. тенге в месяц': '600 тысяч тенге в месяц', '8 млн': '8 миллионов', '2 млрд и 3 трлн': '2 миллиардов и 3 триллионов',
                 '28,8%': '28,8%', 'по ст. 249, п. 3, пп. 2, ч. 1': 'по статья 249, пункт 3, подпункт 2, часть 1',
                 '100 тг и 5 тнг.': '100 тенге и 5 тенге.', 'Итого 5 тыс. Дальше': 'Итого 5 тысяч. Дальше',
                 'ст. стол, статус, т.п.': 'ст. стол, статус, т.п.', '100 руб.': '100 руб.'}
        for src, want in cases.items():
            self.assertEqual(speakable(src), want, src)

    def test_voice_scenes_speaks_and_caches_expanded_text(self):
        class Writing(FakeVoice):
            def synth(self, text, out):
                Path(out).write_bytes(b'RIFF')
                return super().synth(text, out)
        fake = Writing()
        with tempfile.TemporaryDirectory() as tmp:
            voice_scenes(script('Штраф 600 тыс. тенге'), fake, Path(tmp) / 'f', Path(tmp) / 'c')
            first = sorted(p.name for p in (Path(tmp) / 'c').glob('*.json'))
            voice_scenes(script('Штраф 600 тысяч тенге'), fake, Path(tmp) / 'f', Path(tmp) / 'c')
            self.assertEqual(sorted(p.name for p in (Path(tmp) / 'c').glob('*.json')), first)
        self.assertEqual(fake.texts, ['Штраф 600 тысяч тенге'])


class ElevenLabsPronounceTest(unittest.TestCase):
    def test_tenge_softened_for_elevenlabs_only(self):
        from studio.reels.voice import ElevenLabsVoice
        v = ElevenLabsVoice('k', 'vpZPTtZ8M7lCRhLvDsA3', transport=lambda *a: (200, b''))
        self.assertEqual(v.pronounce('Сто тенге. Тенге растёт, а тенгелик — нет.'),
                         'Сто теньгье. Теньгье растёт, а тенгелик — нет.')


class DraftVoiceNameTest(unittest.TestCase):
    def test_prefers_male_yuri(self):
        from studio.reels.voice import draft_voice_name
        listing = ("Katya (Enhanced)    ru_RU    # Привет\nMilena              ru_RU    # Привет\n"
                   "Yuri                ru_RU    # Привет\nYuri (Enhanced)     ru_RU    # Привет\n")
        self.assertEqual(draft_voice_name(listing), 'Yuri (Enhanced)')
        self.assertEqual(draft_voice_name("Milena              ru_RU    # Привет\n"), 'Milena')
        self.assertEqual(draft_voice_name(''), 'Milena')

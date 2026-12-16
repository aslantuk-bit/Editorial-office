import json
import unittest
from fractions import Fraction

from studio.reels import speech as sp
from studio.reels.numwords import numbers_match, spoken_numbers
from studio.reels.store import ReelStore, scenes_hash
from studio.reels.voice import voice_scenes
import tempfile
from pathlib import Path


class NumberWordsTests(unittest.TestCase):
    OK = [('около тридцати пяти процентов', 'около 35%'),
          ('двадцать восемь целых восемь десятых процента', '28,8%'),
          ('ноль целых сто тридцать семь десятитысячных', '0,0137'),
          ('шестьсот тысяч тенге в месяц', '600 тыс. тенге в месяц'),
          ('восемь миллионов', '8 млн'), ('двух миллиардов', '2 млрд'),
          ('в две тысячи двадцать шестом году', 'в 2026 году'),
          ('одна целая пять десятых миллиона', '1,5 млн'), ('полтора миллиона', '1,5 млн'),
          ('от пяти до семи', 'от 5 до 7'), ('сто двадцать три тысячи четыреста пятьдесят шесть', '123 456'),
          ('двести тридцать девять', '239'), ('статья двести сорок девять', 'ст. 249'),
          ('три сотых', '0,03'), ('пятьюстами тенге', '500 тенге'), ('девятнадцатью', '19'),
          ('одиннадцати процентов', '11%'), ('одной тысячи', '1000'), ('двумя тысячами', '2000')]

    def test_accepts_every_case_form(self):
        for speech, voice in self.OK:
            self.assertTrue(numbers_match(voice, speech), (speech, voice))

    def test_rejects_wrong_numbers(self):
        for speech, voice in [('тридцать шесть процентов', '35%'), ('тридцать пять', '35%'), ('тридцать пять процентов', '35'),
                              ('двадцать восемь целых девять десятых процента', '28,8%'), ('шестьсот тысяч', '600 тыс. тенге и 5'),
                              ('пять', '5 и 6'), ('восемь миллионов', '8 тыс.'), ('тридцать пять процентов и 3', '35%')]:
            self.assertFalse(numbers_match(voice, speech), (speech, voice))

    def test_digits_in_speech_rejected_and_dates_unverifiable(self):
        self.assertFalse(numbers_match('35%', '35 процентов'))
        self.assertFalse(numbers_match('до 13.12.2026', 'до тринадцатого декабря'))
        self.assertFalse(sp.needs_speech('до 13.12.2026'))
        self.assertTrue(sp.needs_speech('штраф 10 МРП'))
        self.assertFalse(sp.needs_speech('Подробный разбор — в посте'))

    def test_values(self):
        self.assertEqual(spoken_numbers('двадцать восемь целых восемь десятых процента'), {(Fraction(144, 5), True): 1})


class FakeModel:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def complete(self, messages, schema=None):
        self.calls.append((messages, schema))
        got = self.answers.pop(0)
        return {'speech': got(json.loads(messages[-1]['content'])['phrases'])} if callable(got) else {'speech': got}


def script(*voices):
    return {'scenes': [{'type': 'hook', 'screen': 's', 'voice': v, 'params': {}} for v in voices], 'caption': 'c'}


class FillSpeechTests(unittest.TestCase):
    def run_fill(self, model, *voices):
        return sp.fill_speech(script(*voices), [model], sleep=lambda s: None)

    def test_one_call_fills_only_scenes_with_numbers(self):
        m = FakeModel([['штраф десять МРП']])
        out, warns = self.run_fill(m, 'Штраф 10 МРП', 'Без чисел')
        self.assertEqual(len(m.calls), 1)
        self.assertEqual(json.loads(m.calls[0][0][-1]['content'])['phrases'], ['Штраф 10 МРП'])
        self.assertEqual([s.get('speech') for s in out['scenes']], ['штраф десять МРП', None])
        self.assertEqual(warns, [])

    def test_schema_strict(self):
        self.assertIs(sp.SPEECH_SCHEMA['additionalProperties'], False)
        self.assertEqual(sp.SPEECH_SCHEMA['required'], list(sp.SPEECH_SCHEMA['properties']))

    def test_mismatch_retried_once_then_fixed(self):
        m = FakeModel([['штраф двенадцать МРП'], ['штраф десять МРП']])
        out, warns = self.run_fill(m, 'Штраф 10 МРП')
        self.assertEqual((len(m.calls), out['scenes'][0]['speech'], warns), (2, 'штраф десять МРП', []))

    def test_still_wrong_falls_back_with_warning(self):
        m = FakeModel([['штраф двенадцать МРП'], ['штраф 10 МРП']])
        out, warns = self.run_fill(m, 'Штраф 10 МРП', 'Тут 5 тенге')
        self.assertNotIn('speech', out['scenes'][0])
        self.assertEqual([w['scene'] for w in warns], [0, 1])
        self.assertEqual(len(m.calls), 2)

    def test_wrong_length_or_model_error_is_warning_not_exception(self):
        m = FakeModel([[], []])
        out, warns = self.run_fill(m, 'Штраф 10 МРП')
        self.assertEqual(len(warns), 1)

        class Broken:
            def complete(self, *a, **k):
                raise RuntimeError('нет сети')
        out, warns = sp.fill_speech(script('Штраф 10 МРП'), [Broken()], sleep=lambda s: None)
        self.assertEqual(len(warns), 1)

    def test_existing_speech_kept_and_missing_detected(self):
        s = script('Штраф 10 МРП')
        s['scenes'][0]['speech'] = 'штраф десять МРП'
        self.assertFalse(sp.missing(s))
        m = FakeModel([])
        out, _ = sp.fill_speech(s, [m])
        self.assertEqual((m.calls, out['scenes'][0]['speech']), ([], 'штраф десять МРП'))
        self.assertTrue(sp.missing(script('Штраф 10 МРП')))
        self.assertFalse(sp.missing(script('Без чисел')))

    def test_abbreviation_in_speech_rejected(self):
        m = FakeModel([['шестьсот тыс. тенге'], ['шестьсот тысяч тенге']])
        out, _ = self.run_fill(m, '600 тыс. тенге')
        self.assertEqual(out['scenes'][0]['speech'], 'шестьсот тысяч тенге')


class StoreAndVoiceTests(unittest.TestCase):
    def test_speech_does_not_change_scenes_hash(self):
        a = script('Штраф 10 МРП')
        b = json.loads(json.dumps(a))
        b['scenes'][0]['speech'] = 'штраф десять МРП'
        self.assertEqual(scenes_hash(a), scenes_hash(b))
        b['scenes'][0]['voice'] = 'Другое'
        self.assertNotEqual(scenes_hash(a), scenes_hash(b))

    def test_tts_gets_speech_and_cache_key_follows_it(self):
        class V:
            cache_key = 'fake'

            def __init__(self):
                self.texts = []

            def synth(self, text, out):
                self.texts.append(text)
                Path(out).write_bytes(b'RIFF')
                return 1.0
        s = script('Штраф 10 МРП', 'Без чисел')
        s['scenes'][0]['speech'] = 'штраф десять МРП'
        v = V()
        with tempfile.TemporaryDirectory() as tmp:
            voice_scenes(s, v, Path(tmp) / 'f', Path(tmp) / 'c')
            self.assertEqual(v.texts, ['штраф десять МРП', 'Без чисел'])
            n = len(list((Path(tmp) / 'c').glob('*.json')))
            del s['scenes'][0]['speech']
            voice_scenes(s, v, Path(tmp) / 'f', Path(tmp) / 'c')
            self.assertIn('Штраф 10 МРП', v.texts)
            self.assertEqual(len(list((Path(tmp) / 'c').glob('*.json'))), n)


class ScaleAfterDigitsTest(unittest.TestCase):
    def test_scale_word_after_digits_not_counted_twice(self):
        from studio.reels.numwords import numbers_match
        voice = 'Берём 12 миллионов тенге в год. От 3,6 процента до 30 процентов.'
        speech = 'Берём двенадцать миллионов тенге в год. От трёх целых шести десятых процента до тридцати процентов.'
        self.assertTrue(numbers_match(voice, speech))
        self.assertTrue(numbers_match('Зарплата 600 тысяч тенге.', 'Зарплата шестьсот тысяч тенге.'))
        self.assertFalse(numbers_match('Зарплата 600 тысяч тенге.', 'Зарплата шестьсот тенге.'))

    def test_multiple_forms_spoken_via_mrp(self):
        from studio.reels.numwords import numbers_match
        voice = 'Ставка держится до 8500-кратного МРП. А для предпринимателя — до 230 000-кратного.'
        speech = 'Ставка держится до восьми тысяч пятисот МРП. А для предпринимателя — до двухсот тридцати тысяч МРП.'
        self.assertTrue(numbers_match(voice, speech))

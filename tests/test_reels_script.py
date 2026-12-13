import copy
import unittest

from studio.reels.script import SCRIPT_SCHEMA, SCRIPT_SYSTEM, estimate_seconds, write_script
from studio.server import Application

POST = {'title': 'Порог в 229 млн тенге', 'ai_note': True, 'series': 'Право без воды',
        'body': 'Закон вводит порог 229 млн тенге для сделок. Статья 249 говорит: «не должен превышать 50-кратный минимальный размер». ' * 2,
        'kk_body': 'Заң 229 млн теңге шегін енгізеді.'}


def scene(type_, screen, voice, params=None):
    return {'type': type_, 'screen': screen, 'voice': voice, 'params': params or {}}


GOOD = {'scenes': [
    scene('hook', 'Порог в 229 млн', 'Порог в 229 млн'),
    scene('number', '229 млн', 'Закон вводит порог в 229 млн тенге для сделок, и это касается почти каждого предпринимателя в стране.',
          {'value': '229 млн', 'label': 'тенге'}),
    scene('quote', '', 'Статья 249 говорит прямо: размер не должен превышать пятидесятикратный минимальный, и точка.',
          {'text': 'не должен превышать 50-кратный минимальный размер', 'highlight': ['50-кратный'], 'ref': 'ст. 249'}),
    scene('myth', 'Говорят и так', 'Многие думают, что порог придумали ради налогов, но в тексте закона об этом нет ни слова.',
          {'myth': 'Порог ради налогов', 'norm': 'Порог для сделок'}),
    scene('outro', 'Подробный разбор — в посте', 'Подробный разбор — в посте. Серия: Право без воды. Читайте, там все детали и примеры.'),
], 'caption': 'Порог в 229 млн тенге\nПодробно — в посте в профиле'}


class Scripted:
    def __init__(self, answers):
        self.answers = list(answers);self.calls = [];self.config = {}
    def complete(self, messages, schema=None):
        self.calls.append(copy.deepcopy(messages))
        return copy.deepcopy(self.answers[min(len(self.calls), len(self.answers)) - 1])


def variant(**changes):
    s = copy.deepcopy(GOOD);s.update(changes);return s


def with_scenes(scenes):
    return variant(scenes=scenes)


BAD_NUMBER = copy.deepcopy(GOOD)
BAD_NUMBER['scenes'][1]['screen'] = '999 млн'
BAD_NUMBER['scenes'][1]['params']['value'] = '999 млн'
THREE = with_scenes(GOOD['scenes'][:2] + GOOD['scenes'][-1:])
SEVEN = with_scenes(GOOD['scenes'][:1] + GOOD['scenes'][1:4] * 2 + GOOD['scenes'][-1:])
FIRST_NOT_HOOK = with_scenes(GOOD['scenes'][1:])
LONG_HOOK = copy.deepcopy(GOOD);LONG_HOOK['scenes'][0]['voice'] = 'Порог в 229 млн тенге для всех сделок'
TOO_SHORT = with_scenes([scene('hook', 'а', 'Порог в 229 млн')] + [scene('number', '229 млн', 'Порог.', {'value': '229 млн', 'label': 'тенге'})] * 3
                        + [scene('outro', 'Подробный разбор — в посте', 'Подробный разбор — в посте')])


NOT_OUTRO = with_scenes(GOOD['scenes'][:-1] + [scene('myth', 'Говорят', GOOD['scenes'][-1]['voice'], {'myth': 'а', 'norm': 'б'})])
OUTRO_NO_PHRASE = copy.deepcopy(GOOD);OUTRO_NO_PHRASE['scenes'][-1].update(screen='Вывод', voice='Читайте, там все детали и примеры, которых в ролике нет совсем.')
NO_CAPTION_PHRASE = variant(caption='Порог в 229 млн тенге')


class ScriptTests(unittest.TestCase):
    def test_valid_script_returned_and_checked(self):
        model = Scripted([GOOD])
        s = write_script(POST, [model])
        self.assertTrue(s['checked']);self.assertEqual(s['scenes'][0]['type'], 'hook');self.assertEqual(len(model.calls), 1)
        self.assertIn('Порог в 229 млн тенге', model.calls[0][-1]['content'])

    def test_duration_estimate(self):
        self.assertTrue(20 <= estimate_seconds(GOOD) <= 40, estimate_seconds(GOOD))

    def test_rewrites_once_then_keeps_script_for_author(self):
        model = Scripted([BAD_NUMBER, BAD_NUMBER])
        s = write_script(POST, [model], sleep=lambda s: None)
        self.assertIs(s['checked'], False)                      # не выброшен: автор исправит в редакторе
        self.assertEqual(s['scenes'][1]['screen'], '999 млн');self.assertEqual(len(model.calls), 2)
        self.assertIn('Числа нет в посте', model.calls[1][-1]['content'])
        self.assertEqual(model.calls[1][-2]['role'], 'assistant')

    def test_malformed_second_answer_still_fails(self):
        for bad in ({'scenes': 'x', 'caption': ''}, {'scenes': ['x'], 'caption': ''}, {'caption': 'а'}):
            model = Scripted([bad, bad])
            with self.assertRaises(ValueError):
                write_script(POST, [model], sleep=lambda s: None)

    def test_rewrite_can_fix(self):
        model = Scripted([BAD_NUMBER, GOOD])
        self.assertTrue(write_script(POST, [model])['checked']);self.assertEqual(len(model.calls), 2)

    def test_shape_rules(self):
        for bad in (THREE, SEVEN, FIRST_NOT_HOOK, LONG_HOOK, TOO_SHORT, NOT_OUTRO, OUTRO_NO_PHRASE, NO_CAPTION_PHRASE):
            with self.subTest(bad=bad['scenes'][0]['voice']):
                model = Scripted([bad, bad])
                self.assertIs(write_script(POST, [model])['checked'], False)
                self.assertEqual(len(model.calls), 2)

    def test_non_list_scenes_single_error_without_caption_label(self):
        model = Scripted([{'scenes': 'x', 'caption': 'а'}, {'scenes': 'x', 'caption': 'а'}])
        with self.assertRaises(ValueError) as cm:
            write_script(POST, [model], sleep=lambda s: None)
        self.assertEqual(str(cm.exception), 'Сценарий не прошёл проверку: Нет списка сцен или подписи')

    def test_outro_phrase_checked_per_field_and_non_string_screen(self):
        from studio.reels.script import _shape_errors
        split = copy.deepcopy(GOOD);split['scenes'][-1].update(screen='Всё это написано в', voice='посте целиком')
        self.assertEqual(['В последней сцене (выводе) нужны слова «Подробный разбор — в посте»'],
                         [e for e in _shape_errors(split) if 'выводе' in e])
        odd = copy.deepcopy(GOOD);odd['scenes'][-1]['screen'] = None
        self.assertEqual([e for e in _shape_errors(odd) if 'выв' in e], [])        # голос содержит «в посте»
        odd['scenes'][-1].update(screen=5, voice=7)
        self.assertTrue([e for e in _shape_errors(odd) if 'выводе' in e])
        for e in _shape_errors(THREE) + _shape_errors(NOT_OUTRO):
            self.assertNotIn('outro', e)

    def test_caption_copying_post_rejected(self):
        body = POST['body']
        copied = variant(caption='Закон вводит порог 229 млн тенге для сделок. Статья 249 говорит\nПодробно — в посте в профиле')
        model = Scripted([copied, GOOD])
        self.assertTrue(write_script(POST, [model])['checked'])
        self.assertIn('Подпись повторяет текст поста', model.calls[1][-1]['content'])
        short = variant(caption='Закон вводит порог 229 млн тенге для\nПодробно — в посте в профиле')   # 7 слов
        self.assertTrue(write_script(POST, [Scripted([short])])['checked'])
        kk = variant(caption='Заң 229 млн теңге шегін енгізеді, заң 229 млн теңге шегін енгізеді\nПодробно — в посте в профиле')
        self.assertIs(write_script({**POST, 'kk_body': 'Заң 229 млн теңге шегін енгізеді, заң 229 млн теңге шегін енгізеді'},
                                   [Scripted([kk, kk])])['checked'], False)

    def test_caption_phrase_error_goes_to_model(self):
        model = Scripted([NO_CAPTION_PHRASE, GOOD])
        self.assertTrue(write_script(POST, [model])['checked'])
        self.assertIn('в посте в профиле', model.calls[1][-1]['content'])

    def test_post_without_title_and_kk(self):
        s = write_script({**POST, 'title': '', 'kk_body': ''}, [Scripted([GOOD])])
        self.assertTrue(s['checked'])

    def test_prompt_and_schema(self):
        for rule in ('4–6 сцен', '2,3 слова', 'до 4 слов', 'Подробный разбор — в посте', 'Подробно — в посте в профиле', 'В рамках', 'дословно'):
            self.assertIn(rule, SCRIPT_SYSTEM)
        self.assertEqual(SCRIPT_SCHEMA['required'], ['scenes', 'caption'])
        self.assertEqual(SCRIPT_SCHEMA['properties']['scenes']['items']['properties']['type']['enum'],
                         ['hook', 'number', 'quote', 'compare', 'myth', 'calc', 'outro'])


class RoleTests(unittest.TestCase):
    def test_reels_role_falls_back_to_prepare(self):
        app = Application.__new__(Application)
        seen = []
        import threading
        app.profiles = type('P', (), {'lock': threading.RLock()})()
        app.schedule_consent = lambda: {'p': 'rev'}
        app._configured = lambda role, allow, consent, research=False: seen.append((role, allow, consent)) or 'model'
        self.assertEqual(app.reel_models(), ['model'])
        self.assertEqual(seen, [('reels', True, {'p': 'rev'})])

    def test_configured_reels_uses_prepare_profile_when_empty(self):
        import threading
        from unittest.mock import patch
        used = []
        class Profiles:
            lock = threading.RLock()
            def get(self, pid): used.append(pid);return {}
            def config(self, pid): return {'allow_external': False}
            def revision(self, m): return 'r'
            def snapshot(self, pid): return {'allow_external': False}, 'k'
        class Store:
            def setting(self, name, default=None): return {'prepare': 'P1'}
        app = Application.__new__(Application);app.profiles = Profiles();app.store = Store()
        with patch('studio.server.model_client', lambda cfg, key_loader=None, research=False: 'client'):
            self.assertEqual(app._configured('reels', False, {}), 'client')
        self.assertEqual(used[0], 'P1')

    def test_model_pair_reels(self):
        app = Application.__new__(Application)
        app._configured = lambda role, allow, consent, research=False: role
        import threading
        app.profiles = type('P', (), {'lock': threading.RLock()})()
        self.assertEqual(app.model_pair('reels', False), ('reels', 'reels'))


if __name__ == '__main__':
    unittest.main()

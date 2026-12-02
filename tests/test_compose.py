import unittest
from studio.compose import compose,langs_of,validate_langs
from studio.morning import AI_NOTE

M={'title':'Заголовок','body':'Текст RU.\n\nИсточник: https://x.kz/a','kk_body':'Мәтін KK.\n\nДереккөз: https://x.kz/a','pick':{'kk_title':'Тақырып'}}

class ComposeTests(unittest.TestCase):
    def test_russian_only_is_unchanged(self):
        self.assertEqual(compose(M,['ru']),('Заголовок\n\nТекст RU.\n\nИсточник: https://x.kz/a',AI_NOTE['ru']))
    def test_two_languages_one_post_one_source(self):
        text,footer=compose(M,['ru','kk'])
        self.assertEqual(text,'Заголовок\n\nТекст RU.\n\n🇰🇿 Тақырып\n\nМәтін KK.\n\nИсточник / Дереккөз: https://x.kz/a')
        self.assertEqual(footer,AI_NOTE['ru']+' · '+AI_NOTE['kk']);self.assertNotIn('\n',footer)
    def test_missing_kazakh_falls_back_to_russian(self):
        self.assertEqual(langs_of({**M,'kk_body':'','pick':{'langs':['ru','kk']}}),['ru'])
        self.assertEqual(langs_of({'kk_body':'x','pick':{}},['ru','kk']),['ru','kk'])
    def test_language_choice_validated(self):
        self.assertEqual(validate_langs(['kk','ru']),['ru','kk'])
        for bad in (['kk'],['ru','en'],[],'ru'):
            with self.assertRaises(ValueError):validate_langs(bad)

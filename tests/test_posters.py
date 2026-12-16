"""Пересборка обложек: варианты, проверка текстов, вёрстка всех образов, настоящая картинка."""
import unittest
from pathlib import Path

from studio import posters as P

FULL = {'h1': 'Учебный заголовок на три строки обложки', 'hero': '1 234 567', 'label': 'подпись к числу для проверки', 'line': 'Строка внизу.'}


class PosterTests(unittest.TestCase):
    def test_page_has_nine_different_looks_and_next_page_differs(self):
        a, b = P.variants('id', FULL), P.variants('id', FULL, 1)
        self.assertEqual((len(a), len({s['layout'] for s in a})), (9, 9));self.assertGreaterEqual(len({s['palette'] for s in a}), 7)
        key = lambda s: (s['layout'], s['palette'])
        self.assertFalse({key(s) for s in a} & {key(s) for s in b});self.assertEqual(a, P.variants('id', FULL))
        self.assertNotEqual([key(s) for s in a], [key(s) for s in P.variants('other', FULL)])
        seen = {key(s) for p in range(6) for s in P.variants('id', FULL, p)}
        self.assertGreaterEqual(len(seen), 45)
        for bad in (-1, '1', None, True):
            with self.assertRaises(ValueError):P.variants('id', FULL, bad)

    def test_recent_looks_go_last(self):
        first = [s['layout'] for s in P.variants('id', FULL)][:3]
        page = [s['layout'] for s in P.variants('id', FULL, recent=first)]
        self.assertFalse(set(first) & set(page[:9]))

    def test_new_posts_do_not_repeat_look_or_colour(self):
        last = []
        for n in range(40):
            last.insert(0, tuple(P.assign(f'post{n}', last).split(':')))
        for n in range(30):
            self.assertEqual(len({x[0] for x in last[n:n + 7]}), 7);self.assertEqual(len({x[1] for x in last[n:n + 5]}), 5)
        self.assertEqual(P.assign('x', [], ('chat',)).split(':')[0], 'chat')
        self.assertNotEqual(P.assign('x', [('chat', 'fire')], ('chat',)).split(':')[0], 'chat')

    def test_auto_cover_falls_back_without_chrome(self):
        from unittest.mock import patch
        from studio.cover import render_cover, style_of
        self.assertEqual(style_of({'id': 'a', 'pick': {'cover': 'chat:fire'}}), 'chat:fire')
        for bad in ('chat', 'chat:', 'nope:fire', None, 'oblozhki/a.jpg'):self.assertFalse(P.is_auto(bad))
        with patch('studio.posters.CHROME', '/нет/такого'):
            self.assertTrue(render_cover('Заголовок', style='chat:fire').startswith(b'\xff\xd8'))

    def test_fields_are_checked(self):
        for bad in ({}, {'h1': ' '}, {'h1': 'x' * 161}, {'h1': 'x', 'hero': 5}, {'h1': 'x', 'css': 'y'}, None):
            with self.assertRaises(ValueError):P.clean_fields(bad)
        for bad in ({**FULL, 'layout': 'nope', 'palette': 'fire'}, {**FULL, 'layout': 'poster', 'palette': '#fff'}, None):
            with self.assertRaises(ValueError):P.clean_spec(bad)

    def test_every_look_shows_texts_escaped(self):
        for layout in P.LAYOUTS:
            for palette in P.PALETTES:
                page = P.cover_html({**FULL, 'h1': '<img src=x> налог', 'layout': layout, 'palette': palette})
                self.assertNotIn('<img', page);self.assertIn('&lt;img', page);self.assertIn(FULL['line'], page)
                P.cover_html({'h1': 'Один', 'hero': '', 'label': '', 'line': '', 'layout': layout, 'palette': palette})

    def test_form_takes_bar_numbers_from_series_poster(self):
        got = P.form('Заголовок', None, {'kind': 'bar', 'h1': 'Лозунг', 'a': '1', 'b': '2 млн', 'b_label': 'после', 'line': 'Статья'})
        self.assertEqual(got, {'h1': 'Лозунг', 'hero': '2 млн', 'label': 'после', 'line': 'Статья'})
        self.assertEqual(P.form('Мысль 🔥')['h1'], 'Мысль')

    @unittest.skipUnless(Path(P.CHROME).is_file(), 'нужен Chrome')
    def test_real_picture(self):
        jpeg = P.render({**FULL, 'layout': 'receipt', 'palette': 'fire'})
        self.assertEqual(jpeg[:2], b'\xff\xd8');self.assertGreater(len(jpeg), 40000)


if __name__ == '__main__':
    unittest.main()

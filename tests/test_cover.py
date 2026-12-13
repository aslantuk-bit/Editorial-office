import unittest

from studio.cover import STYLES, DEFAULT_STYLE, render_cover, style_of, next_style


class CoverTests(unittest.TestCase):
    def test_every_layout_draws_a_jpeg(self):
        for style in STYLES:
            with self.subTest(style=style):
                jpeg = render_cover('Кто ответит за ошибку нейросети в госуслугах?', style=style)
                self.assertTrue(jpeg.startswith(b'\xff\xd8') and len(jpeg) > 20000)

    def test_unknown_layout_falls_back(self):
        self.assertTrue(render_cover('Заголовок', style='nope').startswith(b'\xff\xd8'))

    def test_style_of_keeps_chosen_and_spreads_old_posts(self):
        self.assertEqual(style_of({'id': 'a', 'pick': {'cover': 'paper'}}), 'paper')
        self.assertEqual(style_of({'id': 'a', 'pick': {}}), style_of({'id': 'a', 'pick': {'cover': 'bad'}}))
        self.assertGreater(len({style_of({'id': str(i), 'pick': {}}) for i in range(40)}), 3)
        self.assertEqual(style_of({}), DEFAULT_STYLE)

    def test_next_style_goes_round(self):
        seen, s = [], 'night'
        for _ in STYLES:
            s = next_style(s);seen.append(s)
        self.assertEqual(sorted(seen), sorted(STYLES))


if __name__ == '__main__':
    unittest.main()

import unittest

from studio.reels.check import SCENE_LIMITS, check_script, numbers


def one(type_, screen='', voice='', params=None):
    return {'scenes': [{'type': type_, 'screen': screen, 'voice': voice, 'params': params or {}}], 'caption': ''}


class ReelsCheckTests(unittest.TestCase):
    def test_normalizes_number_forms(self):
        self.assertEqual(numbers('15 % и 15 процентов'), ['15%', '15%'])
        self.assertEqual(numbers('8 млн, 8 миллионов, 8 500 МРП, 0,0137'), ['8млн', '8млн', '8500МРП', '0.0137'])

    def test_thousands_group_only_with_three_digits(self):
        self.assertEqual(numbers('100 000 и 2026 15'), ['100000', '2026', '15'])

    def test_number_must_be_in_post(self):
        s = one('number', '229 млн', 'Один тенге — это 229 млн', {'value': '229 млн', 'label': 'x'})
        self.assertEqual(check_script(s, 'порог 229 млн тенге'), [])
        self.assertEqual(check_script(s, 'порог 228 млн'), [{'scene': 0, 'error': 'Числа нет в посте: 229млн'}])

    def test_number_from_kk_text(self):
        s = one('number', '229 млн', '', {'value': '229 млн', 'label': 'x'})
        self.assertEqual(check_script(s, 'порог', 'шек 229 млн'), [])

    def test_caption_numbers_checked(self):
        s = one('hook', 'а', 'а')
        s['caption'] = 'Ставка 12%'
        self.assertEqual(check_script(s, 'ставка 12 процентов'), [])
        self.assertTrue(check_script(s, 'ставка 10%')[0]['error'].startswith('Числа нет в посте'))

    def test_calc_derived_result_recomputed(self):
        row = {'label': 'ИПН', 'a': '100 000', 'op': '%', 'b': '10', 'result': '10 000'}
        s = one('calc', params={'rows': [row]})
        self.assertEqual(check_script(s, 'доход 100 000, ставка 10%'), [])
        row['result'] = '12 000'
        self.assertIn('Расчёт не сходится', check_script(s, 'доход 100 000, ставка 10%')[0]['error'])

    def test_calc_operands_must_be_in_post(self):
        row = {'label': 'x', 'a': '100 000', 'op': '+', 'b': '5', 'result': '100 005'}
        s = one('calc', params={'rows': [row]})
        errs = check_script(s, 'доход 100 000')
        self.assertEqual(errs, [{'scene': 0, 'error': 'Числа нет в посте: 5'}])

    def test_calc_rounding(self):
        row = {'label': 'x', 'a': '10', 'op': '÷', 'b': '3', 'result': '3,33'}
        s = one('calc', params={'rows': [row]})
        self.assertEqual(check_script(s, '10 и 3'), [])

    def test_quote_must_be_verbatim(self):
        s = one('quote', params={'text': 'не должен превышать 50-кратный', 'highlight': [], 'ref': 'ст. 249'})
        self.assertEqual(check_script(s, 'статьи 249: «не должен превышать 50-кратный минимальный»'), [])
        self.assertTrue(check_script(s, 'не может превышать'))

    def test_ref_number_must_be_in_post(self):
        s = one('quote', params={'text': 'не должен превышать', 'highlight': [], 'ref': 'ст. 250'})
        errs = check_script(s, 'статьи 249: не должен превышать')
        self.assertEqual(errs, [{'scene': 0, 'error': 'Числа нет в посте: 250'}])

    def test_highlight_must_be_in_quote(self):
        p = {'text': 'не должен превышать', 'highlight': ['превышать'], 'ref': ''}
        self.assertEqual(check_script(one('quote', params=p), 'не должен превышать'), [])
        p['highlight'] = ['снижать']
        self.assertIn('Выделения нет', check_script(one('quote', params=p), 'не должен превышать')[0]['error'])

    def test_voice_words_rejected_but_pronoun_odin_allowed(self):
        s = one('hook', 'а', 'Через три года')
        self.assertIn('Числа словами', check_script(s, 'три года')[0]['error'])
        self.assertEqual(check_script(one('hook', 'а', 'Один из нас'), 'а'), [])

    def test_unit_words_after_digit_are_not_words(self):
        self.assertEqual(check_script(one('hook', 'а', 'Это 229 миллионов'), 'порог 229 млн'), [])
        self.assertEqual(check_script(one('hook', 'а', 'Это 100 тысяч'), '100 тыс.'), [])
        self.assertIn('Числа словами', check_script(one('hook', 'а', 'Это миллионы'), 'а')[0]['error'])

    def test_calc_operand_suffix_must_match(self):
        row = {'label': 'x', 'a': '5 млн', 'op': '+', 'b': '1', 'result': '6 млн'}
        errs = check_script(one('calc', params={'rows': [row]}), '5 тыс. и 1 млн')
        self.assertIn({'scene': 0, 'error': 'Числа нет в посте: 5млн'}, errs)

    def test_malformed_shapes_return_errors(self):
        post = 'а'
        shapes = [
            one('calc', params={'rows': ['x']}),
            one('calc', params={'rows': 'x'}),
            one('calc', params={}),
            one('calc', params={'rows': []}),
            one('quote', params={'text': 5}),
            one('quote', params={'text': 'а', 'highlight': 'а'}),
            {'scenes': ['x'], 'caption': ''},
            {'scenes': [{'type': 'hook', 'screen': 'а', 'voice': 'а', 'params': 'x'}], 'caption': ''},
            {'scenes': [{'type': 'hook', 'screen': 5, 'voice': 'а', 'params': {}}], 'caption': ''},
            {'scenes': 'x', 'caption': ''},
            [],
        ]
        for sh in shapes:
            errs = check_script(sh, post)
            self.assertTrue(errs and errs[0]['error'].startswith('Неверный формат'), (sh, errs))

    def test_quote_ignores_whitespace_and_quotes(self):
        s = one('quote', params={'text': 'не  должен\nпревышать', 'highlight': [], 'ref': ''})
        self.assertEqual(check_script(s, 'он «не должен превышать» лимит'), [])

    def test_compare_quotes_checked_per_language(self):
        s = one('compare', params={'ru': 'сто руб', 'kk': 'жүз', 'highlight_ru': [], 'highlight_kk': [], 'ref': ''})
        self.assertEqual(check_script(s, 'сто руб', 'жүз'), [])
        self.assertEqual(check_script(s, 'сто руб', 'иное')[0]['error'][:15], 'Цитаты нет в по')

    def test_numbers_in_words_rejected(self):
        s = one('hook', 'Три года', 'Три года назад')
        self.assertIn('Числа словами', check_script(s, 'три года')[0]['error'])

    def test_words_not_falsely_flagged(self):
        s = one('hook', 'Семья стоит пятницу', '')
        self.assertEqual(check_script(s, ''), [])

    def test_scene_text_limits(self):
        # 60 знаков для hook — ориентир; небольшой перебор (до 78) не останавливает сборку, явный — останавливает
        s = one('hook', 'а' * 79, 'а')
        self.assertIn('Слишком длинно', check_script(s, 'а')[0]['error'])
        self.assertEqual(check_script(one('hook', 'а' * 78, 'а'), 'а'), [])
        self.assertEqual(check_script(one('hook', 'а' * 61, 'а'), 'а'), [])
        self.assertEqual(SCENE_LIMITS['quote'], 260)

    def test_article_refs_after_dot_are_numbers(self):
        cases = [('ст.249', ['249']), ('ч.2 ст.249', ['2', '249']), ('п.3)', ['3']),
                 ('пп.1 п.2 ст.100', ['1', '2', '100']), ('100\u202f000', ['100000']),
                 ('100\u00a0000 и 1,5', ['100000', '1.5'])]
        for text, want in cases:
            self.assertEqual(numbers(text), want, text)

    def test_wrong_article_ref_caught(self):
        post = 'По статье 249 штраф'
        s = one('quote', params={'text': 'штраф', 'highlight': [], 'ref': 'ст.250'})
        self.assertEqual(check_script(s, post), [{'scene': 0, 'error': 'Числа нет в посте: 250'}])
        self.assertEqual(check_script(one('quote', params={'text': 'штраф', 'highlight': [], 'ref': 'ст.249'}), post), [])
        self.assertEqual(check_script(one('hook', 'Штраф по ст.300', 'а'), post),
                         [{'scene': 0, 'error': 'Числа нет в посте: 300'}])
        s = one('hook', 'а', 'а')
        s['caption'] = 'См. ст.999'
        self.assertEqual(check_script(s, post), [{'scene': -1, 'error': 'Числа нет в посте: 999'}])

    def test_more_number_words_rejected(self):
        for w in ('одиннадцать', 'двенадцати', 'тринадцатью', 'пятнадцать', 'девятнадцати',
                  'двести', 'двухсот', 'триста', 'трёхсот', 'четыреста', 'пятьсот', 'пятисот',
                  'шестьсот', 'семьсот', 'восемьсот', 'восьмисот', 'девятьсот', 'девятисот',
                  'полтора', 'полторы', 'полутора', 'вдвое', 'втрое', 'дважды', 'трижды'):
            errs = check_script(one('hook', 'а', 'Это ' + w + ' раз'), 'а')
            self.assertTrue(errs and 'Числа словами' in errs[0]['error'], w)

    def test_odin_and_soroka_not_flagged(self):
        for text in ('Один из нас', 'одна беда', 'одного раза', 'Сорока на хвосте'):
            self.assertEqual(check_script(one('hook', 'а', text), 'а'), [], text)
        self.assertIn('Числа словами', check_script(one('hook', 'а', 'сорок дней'), 'а')[0]['error'])

    def test_calc_label_numbers_checked(self):
        row = {'label': 'Ставка за 2027 год', 'a': '100 000', 'op': '%', 'b': '10', 'result': '10 000'}
        errs = check_script(one('calc', params={'rows': [row]}), 'доход 100 000, ставка 10%')
        self.assertEqual(errs, [{'scene': 0, 'error': 'Числа нет в посте: 2027'}])
        row['label'] = 'Ставка 10%'
        self.assertEqual(check_script(one('calc', params={'rows': [row]}), 'доход 100 000, ставка 10%'), [])

    def test_calc_ops_all_forms(self):
        post = 'доход 100 000, 10 и 4'
        cases = [('+', '100 000', '10', '100 010'), ('-', '100 000', '10', '99 990'),
                 ('\u2212', '100 000', '10', '99 990'), ('×', '10', '4', '40'), ('*', '10', '4', '40'),
                 ('÷', '10', '4', '2,5'), ('/', '10', '4', '2,5'), ('%', '100 000', '10', '10 000')]
        for op, a, b, res in cases:
            row = {'label': 'x', 'a': a, 'op': op, 'b': b, 'result': res}
            self.assertEqual(check_script(one('calc', params={'rows': [row]}), post), [], op)
        row = {'label': 'x', 'a': '10', 'op': '\u2212', 'b': '4', 'result': '7'}
        self.assertIn('Расчёт не сходится', check_script(one('calc', params={'rows': [row]}), post)[0]['error'])

    def test_unit_suffix_does_not_span_newline(self):
        self.assertEqual(numbers('10\n%'), ['10'])
        self.assertEqual(numbers('10 %\u00a0и 5\u00a0млн'), ['10%', '5млн'])

    def test_non_string_type_is_format_error(self):
        for typ in ([], ['hook'], {'a': 1}, 5):
            s = {'scenes': [{'type': typ, 'screen': 'а', 'voice': 'а', 'params': {}}], 'caption': ''}
            errs = check_script(s, 'а')
            self.assertTrue(errs and errs[0]['error'].startswith('Неверный формат'), typ)

    def test_semyu_semi_not_flagged_but_sem_forms_are(self):
        for text in ('Семью надо беречь', 'Дело семи пятниц'):
            self.assertEqual(check_script(one('hook', 'а', text), 'а'), [], text)
        for w in ('семь', 'семьдесят', 'семьсот'):
            self.assertIn('Числа словами', check_script(one('hook', 'а', 'Это ' + w), 'а')[0]['error'], w)

    def test_dd_mm_yyyy_is_one_token(self):
        self.assertEqual(numbers('до 13.12.2026 и 1,5'), ['13.12.2026', '1.5'])
        s = one('hook', 'Срок 13.12.2026', 'а')
        self.assertEqual(check_script(s, 'Срок до 13.12.2026'), [])
        self.assertEqual(check_script(s, 'Срок до 13.12.2025'), [{'scene': 0, 'error': 'Числа нет в посте: 13.12.2026'}])
        self.assertEqual(check_script(one('hook', 'Год 2026', 'а'), 'Срок до 13.12.2026')[0]['error'],
                         'Числа нет в посте: 2026')


if __name__ == '__main__':
    unittest.main()

"""Числа русскими словами: разбор в значения для сверки озвучки с текстом сцены.

Понимает все падежи и роды числительных 0–19, десятков, сотен, тысяча/миллион/миллиард/триллион,
«N целых M десятых/сотых/тысячных/десятитысячных…» и «процент*»; порядковые («двадцать шестого») складываются
в число так же, как количественные. Значение — Fraction, процент — отдельный признак.
"""
import re
from collections import Counter
from fractions import Fraction

from .check import _MULT

_E = '(?:ь|и|ью)'
_ONES = {}


def _add(table, value, *forms):
    for f in forms:
        table[f] = Fraction(value)


_add(_ONES, 0, 'ноль', 'нуль', 'ноля', 'нуля', 'нолю', 'нулю', 'нолем', 'нулем', 'ноле', 'нуле')
_add(_ONES, 1, 'один', 'одна', 'одно', 'одну', 'одного', 'одной', 'одному', 'одним', 'одном', 'одни', 'одних', 'одними')
_add(_ONES, 2, 'два', 'две', 'двух', 'двум', 'двумя')
_add(_ONES, 3, 'три', 'трех', 'трем', 'тремя')
_add(_ONES, 4, 'четыре', 'четырех', 'четырем', 'четырьмя')
_add(_ONES, 5, 'пять', 'пяти', 'пятью')
_add(_ONES, 6, 'шесть', 'шести', 'шестью')
_add(_ONES, 7, 'семь', 'семи', 'семью')
_add(_ONES, 8, 'восемь', 'восьми', 'восемью', 'восьмью')
_add(_ONES, 9, 'девять', 'девяти', 'девятью')
_add(_ONES, 10, 'десять', 'десяти', 'десятью')
for n, stem in ((11, 'одиннадцат'), (12, 'двенадцат'), (13, 'тринадцат'), (14, 'четырнадцат'), (15, 'пятнадцат'),
                (16, 'шестнадцат'), (17, 'семнадцат'), (18, 'восемнадцат'), (19, 'девятнадцат'),
                (20, 'двадцат'), (30, 'тридцат')):
    _add(_ONES, n, stem + 'ь', stem + 'и', stem + 'ью')
_add(_ONES, 40, 'сорок', 'сорока')
for n, a, b, c in ((50, 'пятьдесят', 'пятидесяти', 'пятьюдесятью'), (60, 'шестьдесят', 'шестидесяти', 'шестьюдесятью'),
                   (70, 'семьдесят', 'семидесяти', 'семьюдесятью'), (80, 'восемьдесят', 'восьмидесяти', 'восемьюдесятью')):
    _add(_ONES, n, a, b, c)
_add(_ONES, 90, 'девяносто', 'девяноста')
_add(_ONES, 100, 'сто', 'ста')
_add(_ONES, 200, 'двести', 'двухсот', 'двумстам', 'двумястами', 'двухстах')
_add(_ONES, 300, 'триста', 'трехсот', 'тремстам', 'тремястами', 'трехстах')
_add(_ONES, 400, 'четыреста', 'четырехсот', 'четыремстам', 'четырьмястами', 'четырехстах')
for n, a, b, c, d, e in ((500, 'пятьсот', 'пятисот', 'пятистам', 'пятьюстами', 'пятистах'),
                         (600, 'шестьсот', 'шестисот', 'шестистам', 'шестьюстами', 'шестистах'),
                         (700, 'семьсот', 'семисот', 'семистам', 'семьюстами', 'семистах'),
                         (800, 'восемьсот', 'восьмисот', 'восьмистам', 'восемьюстами', 'восьмистах'),
                         (900, 'девятьсот', 'девятисот', 'девятистам', 'девятьюстами', 'девятистах')):
    _add(_ONES, n, a, b, c, d, e)
_add(_ONES, Fraction(3, 2), 'полтора', 'полторы', 'полутора')

_SCALES = [(re.compile(r'тысяч(?:а|и|у|е|ей|ью|ам|ами|ах)?'), 10 ** 3),
           (re.compile(r'миллион(?:а|ов|у|е|ом|ам|ами|ах)?'), 10 ** 6),
           (re.compile(r'миллиард(?:а|ов|у|е|ом|ам|ами|ах)?'), 10 ** 9),
           (re.compile(r'триллион(?:а|ов|у|е|ом|ам|ами|ах)?'), 10 ** 12)]

_END = r'(?:ая|ые|ой|ую|ым|ыми|ых|ое|ого|ому|ом|ый)'
_DENOMS = [(re.compile(r'десятитысячн' + _END), 10 ** 4), (re.compile(r'стотысячн' + _END), 10 ** 5),
           (re.compile(r'миллионн' + _END), 10 ** 6), (re.compile(r'тысячн' + _END), 10 ** 3),
           (re.compile(r'десят' + _END), 10), (re.compile(r'сот' + _END), 100)]
_WHOLE = re.compile(r'цел(?:ая|ых|ое|ой|ую|ым|ыми|ом)')
_PERCENT = re.compile(r'процент\w*')

_ORD_END = r'(?:ый|ой|ая|ое|ые|ого|ому|ым|ом|ую|ых|ыми|ий|ья|ье|ьего|ьей|ьему|ьим|ьем|ью|ьи|ьих|ьими)'
_ORD = [(re.compile(s + _ORD_END), v) for s, v in (
    ('перв', 1), ('втор', 2), ('трет', 3), ('четверт', 4), ('пят', 5), ('шест', 6), ('седьм', 7), ('восьм', 8), ('девят', 9),
    ('десят', 10), ('одиннадцат', 11), ('двенадцат', 12), ('тринадцат', 13), ('четырнадцат', 14), ('пятнадцат', 15),
    ('шестнадцат', 16), ('семнадцат', 17), ('восемнадцат', 18), ('девятнадцат', 19), ('двадцат', 20), ('тридцат', 30),
    ('сороков', 40), ('пятидесят', 50), ('шестидесят', 60), ('семидесят', 70), ('восьмидесят', 80), ('девяност', 90),
    ('сот', 100))]


def _words(text):
    return re.findall(r'[а-я]+|%|\d+', (text or '').lower().replace('ё', 'е'))


def _scale(w):
    for rx, v in _SCALES:
        if rx.fullmatch(w):
            return v
    return None


def _denom(w):
    for rx, v in _DENOMS:
        if rx.fullmatch(w):
            return v
    return None


def _small(w):
    """Значение количественного (или порядкового) слова меньше тысячи; None — не число."""
    if w in _ONES:
        return _ONES[w]
    for rx, v in _ORD:
        if rx.fullmatch(w):
            return Fraction(v)
    return None


def _group(ws, i):
    """Число с позиции i: (значение, следующая позиция) или None."""
    total, group, start = Fraction(0), Fraction(0), i
    while i < len(ws):
        w = ws[i]
        if _scale(w) and (group or total or i > start):
            total += group * _scale(w) if group else _scale(w)
            group = Fraction(0)
        elif _scale(w) and i == start:
            total += _scale(w)      # «тысяча» без числа: 1000
        elif _denom(w) and i > start:
            break
        elif _small(w) is not None:
            group += _small(w)
        else:
            break
        i += 1
    return None if i == start else (total + group, i)


def spoken_numbers(text):
    """Числа, записанные словами: Counter из (значение, процент)."""
    ws = _words(text)
    found, i = [], 0
    while i < len(ws):
        got = _group(ws, i)
        if got is None:
            i += 1
            continue
        value, j = got
        if j < len(ws) and _WHOLE.fullmatch(ws[j]):
            j += 1
            frac = _group(ws, j)
            if frac is not None and frac[1] < len(ws) and _denom(ws[frac[1]]):
                value += frac[0] / _denom(ws[frac[1]])
                j = frac[1] + 1
        elif j < len(ws) and _denom(ws[j]):
            value = value / _denom(ws[j])
            j += 1
        if j < len(ws) and _scale(ws[j]) and value % 1:
            value *= _scale(ws[j])
            j += 1
        percent = j < len(ws) and bool(_PERCENT.fullmatch(ws[j]) or ws[j] == '%')
        found.append((value, percent))
        i = j
    return Counter(found)


def _digit_value(norm):
    m = re.match(r'(\d+)(?:\.(\d+))?(.*)$', norm)
    value = Fraction(m.group(1) + '.' + (m.group(2) or '0'))
    suffix = m.group(3)
    return value * _MULT.get(suffix, 1), suffix == '%'


def digit_numbers(text):
    """Числа, записанные цифрами (как в check.numbers): Counter из (значение, процент) и признак «есть дата»."""
    from .check import numbers
    out, date = Counter(), False
    for n in numbers(text):
        if re.fullmatch(r'\d{1,2}\.\d{1,2}\.\d{4}', n):
            date = True
        else:
            out[_digit_value(n)] += 1
    return out, date


def has_digits(text):
    return bool(re.search(r'[\d%]', text or ''))


def numbers_match(voice, speech):
    """True, если в speech те же числа (и тот же процент/не процент), что в voice; в speech нет цифр."""
    if has_digits(speech):
        return False
    want, date = digit_numbers(voice)
    if date:
        return False
    # «12 миллионов», «600 тысяч»: слово-множитель после цифр уже учтено в digit_numbers, отдельным числом его не считаем
    words_only = re.sub(r'\d[\d\s.,]*\s*(?:тысяч|миллион|миллиард|триллион)[а-яё]*', ' ', voice or '', flags=re.I)
    want = want + spoken_numbers(words_only)
    return want == spoken_numbers(speech)

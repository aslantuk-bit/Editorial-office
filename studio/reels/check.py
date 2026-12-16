"""Проверка сценария Reels: каждое число и цитата должны быть из текста поста."""
import re

SCENE_LIMITS = {'hook': 60, 'number': 90, 'quote': 260, 'compare': 220, 'myth': 200, 'calc': 160, 'outro': 120}
# Пределы — ориентир для модели (они в подсказке сценария). Шаблон сам уменьшает шрифт и честно отказывает,
# если текст не влезает и при 44 px; поэтому сборку останавливает только явный перебор, а не 92 знака из 90.
SCENE_SLACK = 1.3

_SUFFIXES = (r'%|процент\w*|тысяч\w*|тыс\.?|миллиард\w*|млрд|миллион\w*|млн'
             r'|(?:МРП|МЗП|ЕТЖ|АЕК)(?![A-Za-zА-Яа-яЁё])')
_GROUP = '[ \u00a0\u202f]'      # пробел, неразрывный и узкий неразрывный пробел между тысячами
# Не начинаем число внутри другого («1,5» → не «5»), но «ст.249», «ч.2», «п.3)» — числа.
_NUM = re.compile(
    r'(?<!\d)(?<!\d[.,])(?:(?P<date>\d{1,2}\.\d{1,2}\.\d{4})(?!\d)'
    r'|(?P<int>\d{1,3}(?:' + _GROUP + r'\d{3})+|\d+)(?P<frac>[.,]\d+)?(?:[ \t\u00a0\u202f]*(?P<suf>' + _SUFFIXES + r'))?)', re.I)

_SUFFIX_NORM = [
    (re.compile(r'^(?:%|процент\w*)$', re.I), '%'),
    (re.compile(r'^тыс', re.I), 'тыс'),
    (re.compile(r'^(?:млрд|миллиард\w*)$', re.I), 'млрд'),
    (re.compile(r'^(?:млн|миллион\w*)$', re.I), 'млн'),
]
_MULT = {'тыс': 1e3, 'млн': 1e6, 'млрд': 1e9}

# Числительные целыми словами (чтобы «семья», «пятница», «стоит» не считались числами).
# «один/одна» не считаем (местоимение), «сорока» тоже (чаще птица, чем «сорока лет»);
# «семью» и «семи» тоже не берём: чаще «семья» (творительный) и «семи-», чем число.
_WORD_NUM = re.compile(
    r'(?:дв(?:а|е|ух|ум|умя|ое)|тр(?:и|ёх|ех|ем|емя|ое)'
    r'|четыр(?:е|ёх|ех|ем|ьмя)'
    r'|(?:одинн|двен|трин|четырн|пятн|шестн|семн|восемн|девятн)адцат\w*'
    r'|(?:пят|шест|восем|девят)(?:ь|и|ью)|семь'
    r'|(?:пят|шест|сем|восем)ьдесят\w*|девяност\w*'
    r'|десят(?:ь|и|ью|ок|ка|ков)|двадцат\w*|тридцат\w*|сорок|сто|ста'
    r'|двести|триста|четыреста|(?:пять|шесть|семь|восемь|девять)сот'
    r'|(?:двух|тр[её]х|четыр[её]х|пяти|шести|семи|восьми|девяти)(?:сот\w*|стах)'
    r'|(?:двум|тр[её]м|четыр[её]м|пяти|шести|семи|восьми|девяти)стам'
    r'|(?:двумя|тремя|четырьмя|пятью|шестью|семью|восемью|восьмью|девятью)стами'
    r'|полтор[аы]|полутор\w*|вдвое|втрое|вчетверо|дважды|трижды|четырежды'
    r'|тысяч\w*|миллион\w*|миллиард\w*)')


def _norm(digits, frac, suffix):
    out = re.sub(_GROUP, '', digits) + ((frac or '').replace(',', '.'))
    if suffix:
        for rx, rep in _SUFFIX_NORM:
            if rx.match(suffix):
                return out + rep
        return out + suffix.upper()
    return out


def numbers(text):
    # дата дд.мм.гггг — одно число целиком («13.12.2026»), а не «13.12» и потерянный год
    return [m.group('date') or _norm(m.group('int'), m.group('frac'), m.group('suf'))
            for m in _NUM.finditer(text or '')]


def _core(norm):
    return re.match(r'[\d.]+', norm).group(0)


def _value(s):
    """Число из строки: (значение с учётом тыс/млн/млрд, множитель, знаков после запятой) или None."""
    ns = numbers(s)
    if not ns:
        return None
    m = re.match(r'(\d+)(?:\.(\d+))?(.*)$', ns[0])
    mult = _MULT.get(m.group(3), 1)
    return float(m.group(1) + '.' + (m.group(2) or '0')) * mult, mult, len(m.group(2) or '')


def _strings(obj, skip=()):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k not in skip:
                yield from _strings(v, skip)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v, skip)


_NOT_CLAIMS = ('highlight', 'highlight_ru', 'highlight_kk')   # слова из цитаты: числа не проверяем
_NOT_SHOWN = _NOT_CLAIMS + ('ref',)   # ссылка на статью не входит в текст на экране


def _plain(s):
    s = re.sub(r'[«»"“”„]', '', s or '')
    return re.sub(r'\s+', ' ', s).strip()


def _calc_expected(a, op, b):
    if op == '+':
        return a + b
    if op in ('-', '\u2212'):
        return a - b
    if op in ('×', '*'):
        return a * b
    if op in ('÷', '/'):
        return a / b
    if op == '%':
        return a * b / 100
    raise ValueError(op)


def _check_calc(i, rows, post_all, post_cores, allowed):
    errs = []
    for row in rows if isinstance(rows, list) else []:
        for key in ('a', 'b'):
            val = str(row.get(key, ''))
            ns = numbers(val)
            if not ns:
                errs.append({'scene': i, 'error': f'Расчёт не сходится: нет числа в «{val}»'})
            else:
                for n in ns:
                    if n not in post_all and (n != _core(n) or n not in post_cores):
                        errs.append({'scene': i, 'error': f'Числа нет в посте: {n}'})
        a, b, r = _value(str(row.get('a', ''))), _value(str(row.get('b', ''))), _value(str(row.get('result', '')))
        if a is None or b is None or r is None:
            errs.append({'scene': i, 'error': f'Расчёт не сходится: не разобрать строку «{row.get("label", "")}»'})
            continue
        op = row.get('op')
        try:
            exp = _calc_expected(a[0], op, b[0])
        except (ValueError, ZeroDivisionError):
            errs.append({'scene': i, 'error': f'Расчёт не сходится: действие «{op}» в строке «{row.get("label", "")}»'})
            continue
        tol = 0.5 * 10 ** (-r[2]) * r[1] + 1e-9
        if abs(exp - r[0]) > tol:
            errs.append({'scene': i, 'error': f'Расчёт не сходится: {row.get("a")} {op} {row.get("b")} ≠ {row.get("result")}'})
        allowed.update(numbers(str(row.get('result', ''))))
    return errs


def _bad(i, what):
    return {'scene': i, 'error': f'Неверный формат: {what}'}


def _format_errors(i, sc):
    if not isinstance(sc, dict):
        return [_bad(i, 'сцена не объект')]
    errs = []
    for key in ('type', 'screen', 'voice'):
        if sc.get(key) is not None and not isinstance(sc.get(key), str):
            errs.append(_bad(i, f'«{key}» не строка'))
    params = sc.get('params')
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return errs + [_bad(i, '«params» не объект')]
    typ = sc.get('type') if isinstance(sc.get('type'), str) else ''
    str_keys = {'quote': ['text'], 'compare': ['ru', 'kk'], 'myth': ['myth', 'norm'], 'number': ['value', 'label']}
    for key in str_keys.get(typ, []):
        if key in params and not isinstance(params[key], str):
            errs.append(_bad(i, f'«{key}» не строка'))
    for key in ('highlight', 'highlight_ru', 'highlight_kk'):
        v = params.get(key)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            errs.append(_bad(i, f'«{key}» не список строк'))
    if 'ref' in params and not isinstance(params['ref'], str):
        errs.append(_bad(i, '«ref» не строка'))
    if typ == 'calc':
        rows = params.get('rows')
        if not isinstance(rows, list) or not rows:
            errs.append(_bad(i, 'calc: «rows» должен быть непустым списком'))
        else:
            for r in rows:
                if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in ('a', 'op', 'b', 'result')):
                    errs.append(_bad(i, 'calc: строка расчёта должна быть объектом со строками a, op, b, result'))
                    break
    return errs


def check_script(script, ru, kk=''):
    if not isinstance(script, dict) or not isinstance(script.get('scenes'), list):
        return [_bad(-1, 'нет списка scenes')]
    ru, kk = ru or '', kk or ''
    errors = []
    post_all = set(numbers((ru or '') + ' ' + (kk or '')))
    post_cores = {_core(n) for n in post_all}
    ru_p, kk_p = _plain(ru), _plain(kk)
    both_p = ru_p + ' ' + kk_p

    for i, sc in enumerate(script['scenes']):
        fe = _format_errors(i, sc)
        if fe:
            errors += fe
            continue
        typ = sc.get('type') or ''
        params = sc.get('params') or {}
        screen, voice = sc.get('screen', '') or '', sc.get('voice', '') or ''
        allowed = set(post_all)

        if typ == 'calc':
            errors += _check_calc(i, params.get('rows'), post_all, post_cores, allowed)
            labels = [r.get('label') for r in params.get('rows') or [] if isinstance(r.get('label'), str)]
            texts = [screen, voice] + labels + list(_strings({k: v for k, v in params.items() if k != 'rows'}, _NOT_CLAIMS))
        else:
            texts = [screen, voice] + list(_strings(params, _NOT_CLAIMS))
        seen = []
        for n in numbers(' \n'.join(texts)):
            if n not in allowed and n not in seen:
                seen.append(n)
                errors.append({'scene': i, 'error': f'Числа нет в посте: {n}'})

        words = []
        for field in (screen, voice):
            for m in re.finditer(r'[а-яё]+', field.lower()):
                w = m.group(0)
                # «229 миллионов», «100 тысяч»: единица после цифры, не число словами
                unit = re.match(r'(?:тысяч|миллион|миллиард)', w) and re.search(r'\d\s*$', field[:m.start()])
                if _WORD_NUM.fullmatch(w) and not unit and w not in words:
                    words.append(w)
        if words:
            errors.append({'scene': i, 'error': 'Числа словами: ' + ', '.join(words) + ' (писать цифрами)'})

        limit = SCENE_LIMITS.get(typ)
        if limit:
            size = len(screen) + sum(len(s) for s in _strings(params, _NOT_SHOWN))
            if size > int(limit * SCENE_SLACK):
                errors.append({'scene': i, 'error': f'Слишком длинно: {size} знаков, максимум {limit}'})

        quotes, hl = [], []
        if typ == 'quote':
            quotes.append((params.get('text', ''), both_p))
            hl = [(params.get('text', ''), params.get('highlight'))]
        elif typ == 'compare':
            quotes += [(params.get('ru', ''), ru_p), (params.get('kk', ''), kk_p)]
            hl = [(params.get('ru', ''), params.get('highlight_ru')), (params.get('kk', ''), params.get('highlight_kk'))]
        for text, marks in hl:
            for mk in marks or []:
                if _plain(mk) and _plain(mk) not in _plain(text):
                    errors.append({'scene': i, 'error': f'Выделения нет в цитате: {_plain(mk)[:80]}'})
        for q, hay in quotes:
            qp = _plain(q)
            if not qp or qp not in hay:
                errors.append({'scene': i, 'error': f'Цитаты нет в посте: {qp[:80]}'})

    cap = script.get('caption', '')
    if not isinstance(cap, str):
        errors.append(_bad(-1, '«caption» не строка'))
        cap = ''
    for n in dict.fromkeys(numbers(cap)):
        if n not in post_all:
            errors.append({'scene': -1, 'error': f'Числа нет в посте: {n}'})
    return errors

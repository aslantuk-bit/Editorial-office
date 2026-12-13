"""Сценарий Reels: модель пишет сцены и подпись, код проверяет форму и каждую цифру."""
import json
import re
import time

from ..morning import ask
from .check import check_script

SCENE_TYPES = ['hook', 'number', 'quote', 'compare', 'myth', 'calc', 'outro']

PARAM_KEYS = ['value', 'label', 'text', 'highlight', 'ref', 'ru', 'kk', 'highlight_ru', 'highlight_kk', 'myth', 'norm', 'rows']

SCRIPT_SCHEMA = {
    'type': 'object',
    'properties': {
        'scenes': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {
                'type': {'type': 'string', 'enum': SCENE_TYPES},
                'screen': {'type': 'string'},
                'voice': {'type': 'string'},
                'params': {'type': 'object', 'properties': {
                    'value': {'type': 'string'}, 'label': {'type': 'string'},
                    'text': {'type': 'string'}, 'highlight': {'type': 'array', 'items': {'type': 'string'}},
                    'ref': {'type': 'string'},
                    'ru': {'type': 'string'}, 'kk': {'type': 'string'},
                    'highlight_ru': {'type': 'array', 'items': {'type': 'string'}},
                    'highlight_kk': {'type': 'array', 'items': {'type': 'string'}},
                    'myth': {'type': 'string'}, 'norm': {'type': 'string'},
                    'rows': {'type': 'array', 'items': {
                        'type': 'object',
                        'properties': {k: {'type': 'string'} for k in ('label', 'a', 'op', 'b', 'result')},
                        'required': ['label', 'a', 'op', 'b', 'result'], 'additionalProperties': False}},
                }, 'required': PARAM_KEYS, 'additionalProperties': False},
            },
            'required': ['type', 'screen', 'voice', 'params'], 'additionalProperties': False,
        }},
        'caption': {'type': 'string'},
    },
    'required': ['scenes', 'caption'], 'additionalProperties': False,
}

SCRIPT_SYSTEM = """Ты пишешь сценарий короткого вертикального ролика (Reels) по юридическому посту. Ответ — JSON по схеме: список сцен и подпись к ролику.

Правила сценария:
- 4–6 сцен, 20–40 секунд, около 2,3 слова в секунду голоса.
- Первая сцена — `hook`: одна фраза до 4 слов (произносится за 1,5 секунды), на экране крупно.
- Одна мысль на ролик. Не пересказывай пост целиком.
- Последняя сцена — `outro`: в voice вывод и слова «Подробный разбор — в посте»; в screen только вывод.
- Числа, проценты, суммы и номера статей пиши только цифрами и только такие, какие есть в тексте поста. Ничего не округляй и не выводи сам; для расчёта (`calc`) бери исходные числа из поста.
- Цитаты норм бери дословно из текста поста, без пересказа и сокращений внутри цитаты.
- Тексты пиши по правилам humanizer-ru: без канцелярита и штампов нейросети, без зачинов «В рамках», «С учётом», «Исходя из», без цепочек существительных, живыми глаголами, фразы разной длины.

Типы сцен и их params:
- `hook`: params пустой, на экране одна фраза (screen).
- `number`: value (число с единицей, как в посте), label (подпись под числом).
- `quote`: text (цитата дословно), highlight (список слов из цитаты для подсветки), ref (ссылка на статью, например «ст. 249»).
- `compare`: ru и kk (цитаты нормы дословно из русского и казахского текста), highlight_ru и highlight_kk (слова расхождения), ref.
- `myth`: myth («Говорят: …»), norm («В кодексе: …»).
- `calc`: rows — 2–4 строки расчёта {label, a, op, b, result}; a и b есть в посте, result считается верно.
- `outro`: в screen — только вывод (одна короткая мысль), без слов «Подробный разбор — в посте» и без названия серии; эти слова произносятся голосом (voice) и показываются программой отдельной строкой.
Поле voice — то, что произносит голос, screen — текст на экране. В voice пиши единицы полными словами: «тысяч», «миллионов», «миллиардов», «процентов», «статья», «тенге» (числа при этом цифрами). Сокращения («тыс.», «млн», «ст.», «%») допустимы только в screen и params.
В params всегда указывай все поля; те, что для типа сцены не нужны, оставляй пустыми: "" для строк и [] для списков.

Подпись к ролику (caption): зацепка в 1–2 строки и последняя строка «Подробно — в посте в профиле». Полный текст поста и его предложения дословно в подпись не повторяй. Если пост написан с помощью ИИ, строку об этом добавит программа, сам её не пиши."""

REWRITE = 'Сценарий не прошёл проверку. Ошибки:\n{errors}\nПерепиши сценарий целиком, исправив все ошибки, и верни JSON по той же схеме.'


def _str(v):
    return v if isinstance(v, str) else ''


def clean_params(script):
    """Модель заполняет все поля params (схема так требует); пустые "" и [] убираем: дальше сценарий выглядит как раньше."""
    scenes = script.get('scenes') if isinstance(script, dict) else None
    if isinstance(scenes, list):
        for sc in scenes:
            if isinstance(sc, dict) and isinstance(sc.get('params'), dict):
                sc['params'] = {k: v for k, v in sc['params'].items() if v != '' and v != []}
    return script


def estimate_seconds(script):
    scenes = script.get('scenes') or []
    words = sum(len(re.findall(r'\w+', _str(s.get('voice')))) for s in scenes if isinstance(s, dict))
    return words / 2.3 + 0.3 * len(scenes)


COPY_RUN = 8   # столько слов подряд из поста в подписи — уже пересказ дословно


def _words(text):
    return re.findall(r'\w+', (text or '').lower())


def _copied_run(caption, bodies):
    """Первый отрезок из COPY_RUN слов подряд, общий у подписи и текста поста (без регистра и знаков)."""
    cw = _words(caption)
    if len(cw) < COPY_RUN:
        return None
    for body in bodies:
        bw = _words(body)
        grams = {tuple(bw[i:i + COPY_RUN]) for i in range(len(bw) - COPY_RUN + 1)}
        for i in range(len(cw) - COPY_RUN + 1):
            if tuple(cw[i:i + COPY_RUN]) in grams:
                return ' '.join(cw[i:i + COPY_RUN])
    return None


def _shape_errors(script, post=None):
    scenes = script.get('scenes')
    if not isinstance(scenes, list) or not isinstance(script.get('caption', ''), str):
        return ['Нет списка сцен или подписи']
    errors = []
    if not 4 <= len(scenes) <= 6:
        errors.append(f'Сцен должно быть от 4 до 6, а не {len(scenes)}')
    if not scenes or not isinstance(scenes[0], dict) or scenes[0].get('type') != 'hook':
        errors.append('Первая сцена должна быть hook')
    elif len(re.findall(r'\w+', _str(scenes[0].get('voice')))) > 4:
        errors.append('Голос в hook — не больше 4 слов')
    if scenes and isinstance(scenes[-1], dict):
        last = scenes[-1]
        if last.get('type') != 'outro':
            errors.append('Последняя сцена (вывод) должна быть выводом')
        else:
            fields = [last.get(k) for k in ('screen', 'voice')]
            if not any(isinstance(f, str) and 'в посте' in f.lower() for f in fields):
                errors.append('В последней сцене (выводе) нужны слова «Подробный разбор — в посте»')
    if 'Подробно — в посте в профиле' not in (script.get('caption') or ''):
        errors.append('В подписи нужна строка «Подробно — в посте в профиле»')
    if post:
        run = _copied_run(script.get('caption'), [post.get('body'), post.get('kk_body')])
        if run:
            errors.append(f'Подпись повторяет текст поста дословно («{run}…»): напиши зацепку своими словами')
    if scenes and all(isinstance(s, dict) for s in scenes):
        seconds = estimate_seconds(script)
        if not 20 <= seconds <= 40:
            errors.append(f'Длительность по тексту голоса {seconds:.0f} с, нужно от 20 до 40 с (около 2,3 слова в секунду)')
    return errors


def _all_errors(script, post):
    errors = _shape_errors(script, post)
    if not isinstance(script.get('scenes'), list) or not isinstance(script.get('caption', ''), str):
        return errors       # форму скажет одна строка, подробная проверка по такому сценарию не имеет смысла
    errors += [(f'Сцена {e["scene"] + 1}: ' if e['scene'] >= 0 else 'Подпись: ') + e['error']
               for e in check_script(script, post.get('body') or '', post.get('kk_body') or '')]
    return errors


def _prompt(post):
    data = {'title': post.get('title') or '', 'body': post.get('body') or '',
            'kk_body': post.get('kk_body') or '', 'series': post.get('series') or ''}
    return 'Пост:\n' + json.dumps(data, ensure_ascii=False)


def write_script(post, models, sleep=time.sleep):
    messages = [{'role': 'system', 'content': SCRIPT_SYSTEM}, {'role': 'user', 'content': _prompt(post)}]
    script = clean_params(ask(models, messages, SCRIPT_SCHEMA, sleep=sleep))
    errors = _all_errors(script, post)
    if errors:
        messages += [{'role': 'assistant', 'content': json.dumps(script, ensure_ascii=False)},
                     {'role': 'user', 'content': REWRITE.format(errors='\n'.join('- ' + e for e in errors))}]
        script = clean_params(ask(models, messages, SCRIPT_SCHEMA, sleep=sleep))
        errors = _all_errors(script, post)
    if errors:
        if not _editable(script):
            raise ValueError('Сценарий не прошёл проверку: ' + '; '.join(errors))
        # Вторую попытку не выбрасываем: сценарий сохраняется с ошибками, автор правит его в редакторе.
        # Собрать его нельзя, пока проверка не чиста (start_render отказывает при непустом check).
        return {**script, 'checked': False}
    return {**script, 'checked': True}


def _editable(script):
    scenes = script.get('scenes') if isinstance(script, dict) else None
    return isinstance(scenes, list) and bool(scenes) and all(isinstance(s, dict) for s in scenes) \
        and isinstance(script.get('caption', ''), str)

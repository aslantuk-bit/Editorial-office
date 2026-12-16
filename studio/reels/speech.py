"""Озвучиваемый текст сцен: числа словами в нужных падежах, цифры в voice остаются для проверки.

Один запрос модели на сценарий; каждое число из ответа сверяется детерминированно (numwords) с числами voice.
Не сошлось — один повтор, потом сцена озвучивается цифрами и в ролике остаётся предупреждение (сборку не блокирует).
"""
import json
import time

from ..morning import ask
from .numwords import digit_numbers, has_digits, numbers_match
from .voice import speakable

SPEECH_SCHEMA = {
    'type': 'object',
    'properties': {'speech': {'type': 'array', 'items': {'type': 'string'}}},
    'required': ['speech'],
    'additionalProperties': False,
}

SPEECH_SYSTEM = """Ты готовишь текст для диктора русского ролика. На входе список фраз; на выходе список (speech) той же длины, фраза к фразе.

Правила:
- Каждое число запиши русскими словами в правильном падеже, роде и числе по смыслу фразы: «около 35%» — «около тридцати пяти процентов»; «28,8%» — «двадцать восемь целых восемь десятых процента»; «0,0137» — «ноль целых сто тридцать семь десятитысячных»; «2 млн» — «два миллиона»; «600 тыс. тенге» — «шестьсот тысяч тенге»; «в 2026 году» — «в две тысячи двадцать шестом году»; «ст. 249» — «статья двести сорок девять».
- Кратные формы с цифрами («до 8500-кратного МРП», «до 230 000-кратного») говори через «до … МРП»: «до восьми тысяч пятисот МРП», «до двухсот тридцати тысяч МРП». Не склеивай число и «-кратный» в одно слово.
- Цифр, знака % и сокращений («тыс.», «млн», «ст.», «п.») быть не должно; единицы пиши полными словами. Аббревиатуру «МРП» оставь как есть.
- Числа не округляй, не меняй и не добавляй новых; порядок и количество чисел сохрани.
- Всё остальное оставь слово в слово, как во фразе: без пересказа, без новых слов, знаки препинания те же.
"""


def needs_speech(voice) -> bool:
    """Нужна ли отдельная речь: в voice есть числа цифрами (а даты сверить нельзя — их озвучивают как есть)."""
    if not isinstance(voice, str) or not has_digits(voice):
        return False
    nums, date = digit_numbers(voice)
    return bool(nums) and not date


def _ask(voices, models, sleep):
    messages = [{'role': 'system', 'content': SPEECH_SYSTEM},
                {'role': 'user', 'content': json.dumps({'phrases': voices}, ensure_ascii=False)}]
    got = ask(models, messages, SPEECH_SCHEMA, sleep=sleep).get('speech')
    return got if isinstance(got, list) and len(got) == len(voices) else [None] * len(voices)


def _good(voice, speech) -> bool:
    return isinstance(speech, str) and bool(speech.strip()) and speakable(speech) == speech and numbers_match(voice, speech)


def fill_speech(script, models, sleep=time.sleep):
    """(новый сценарий, предупреждения). Заполняет speech у сцен, где её нет; уже готовые не трогает.
    Любой сбой модели — предупреждение, не ошибка: озвучка пойдёт по voice."""
    scenes = [dict(s) for s in script.get('scenes') or []]
    todo = [i for i, s in enumerate(scenes) if not (isinstance(s.get('speech'), str) and s['speech'].strip())
            and needs_speech(s.get('voice'))]
    for i, s in enumerate(scenes):
        if i not in todo and not needs_speech(s.get('voice')):
            s.pop('speech', None)      # без чисел цифрами отдельная речь не нужна
    warnings = []
    for attempt in range(2):
        if not todo:
            break
        try:
            got = _ask([scenes[i]['voice'] for i in todo], models, sleep)
        except Exception:
            got = [None] * len(todo)
        left = []
        for i, speech in zip(todo, got):
            if _good(scenes[i]['voice'], speech):
                scenes[i]['speech'] = speech.strip()
            else:
                left.append(i)
        todo = left
    for i in todo:
        scenes[i].pop('speech', None)
        warnings.append({'scene': i, 'error': 'Числа в озвучке не сошлись с текстом: сцена озвучена по цифрам'})
    return {**script, 'scenes': scenes}, warnings


def missing(script) -> bool:
    """Есть ли сцены, которым нужна речь, а её нет."""
    return any(isinstance(s, dict) and needs_speech(s.get('voice')) and not (isinstance(s.get('speech'), str) and s['speech'].strip())
               for s in (script or {}).get('scenes') or [])

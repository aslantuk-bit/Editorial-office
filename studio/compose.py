"""Text of a pick as it goes out: Russian, or Russian and Kazakh in one post."""
import re
from .morning import AI_NOTE

LANGS = ('ru', 'kk')
LIMITS = {'telegram': 4096, 'facebook': 63206, 'instagram': 2200}
_SOURCE = re.compile(r'\n\s*(Источник|Дереккөз|Source)\s*:\s*(\S+)\s*$')


def split_source(body):
    body = (body or '').rstrip()
    found = _SOURCE.search(body)
    return (body[:found.start()].rstrip(), found.group(2)) if found else (body, None)


def langs_of(m, default=('ru',)):
    langs = (m.get('pick') or {}).get('langs') or list(default)
    if 'kk' in langs and not (m.get('kk_body') or '').strip():
        langs = ['ru']          # no Kazakh text yet: the post goes in Russian
    return [l for l in LANGS if l in langs] or ['ru']


def compose(m, langs):
    """(content, footer) for delivery."""
    if langs == ['ru']:
        return m['title'].strip() + '\n\n' + m['body'].strip(), AI_NOTE['ru']
    ru, url = split_source(m['body'])
    kk, kk_url = split_source(m.get('kk_body'))
    kk_title = ((m.get('pick') or {}).get('kk_title') or m['title']).strip()
    parts = [m['title'].strip(), ru, '🇰🇿 ' + kk_title, kk]
    url = url or kk_url
    if url:
        parts.append('Источник / Дереккөз: ' + url)
    return '\n\n'.join(parts), AI_NOTE['ru'] + ' · ' + AI_NOTE['kk']


def validate_langs(value):
    if not isinstance(value, list) or not value or 'ru' not in value or set(value) - set(LANGS):
        raise ValueError('Язык поста: русский или русский и казахский')
    return [l for l in LANGS if l in value]


# Казахский текст первым комментарием, когда два языка не влезают в один пост (13.12.2026).
# Instagram и страница Facebook; Telegram по-прежнему получает только русский.
COMMENT_LIMITS = {'telegram': 4096, 'facebook': 8000, 'instagram': 2200}


def kk_comment(m, platform, ai_note=True):
    """Части казахского комментария: обычно одна; длинный текст режется по абзацам."""
    kk, _ = split_source(m.get('kk_body'))
    if not kk.strip():
        return []
    title = ((m.get('pick') or {}).get('kk_title') or '').strip()
    text = ('🇰🇿 ' + title + '\n\n' if title else '🇰🇿 ') + kk.strip()
    limit = COMMENT_LIMITS.get(platform, 2200)
    # Строка об ИИ есть в самом посте; в комментарий она идёт, только если не мешает уложиться в один.
    if ai_note and len(text) + 2 + len(AI_NOTE['kk']) <= limit:
        text += '\n\n' + AI_NOTE['kk']
    parts, cur = [], ''
    def push(piece, sep):
        nonlocal cur
        if cur and len(cur) + len(sep) + len(piece) <= limit:
            cur += sep + piece
        else:
            if cur:
                parts.append(cur)
            cur = piece
    for para in text.split('\n\n'):
        if len(para) <= limit:
            push(para, '\n\n');continue
        sep = '\n\n'                          # абзац длиннее лимита: дописываем его по словам
        for word in para.split(' '):
            while len(word) > limit:
                push(word[:limit], sep);word = word[limit:];sep = ' '
            push(word, sep);sep = ' '
    if cur:
        parts.append(cur)
    return parts

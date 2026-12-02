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

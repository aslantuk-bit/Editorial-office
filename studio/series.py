"""Серии: заранее написанные посты со своими обложками.

Серия живёт отдельным блоком внизу «Подборки» и не смешивается с утренними постами. Пост серии
это обычный пост подборки (материал с pick), у которого есть pick.series (slug, заголовок серии,
порядок, подпись дня) и pick.cover_file: готовая обложка вместо нарисованной по заголовку.
Файлы серии лежат в data/series/<slug>/ рядом с базой.
"""
import base64
import re
import shutil
from pathlib import Path

SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
CATEGORY = 'life'


def files_dir(store):
    return Path(store.path).parent / 'series'


def is_series(material):
    return bool(((material or {}).get('pick') or {}).get('series'))


def series_file(store, rel):
    """Path of a series file named in pick (cover_file, attachment); never outside data/series."""
    if not isinstance(rel, str) or not rel:
        raise KeyError(rel)
    root = files_dir(store).resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        raise KeyError(rel)
    return path


def own_style(material):
    """Метка своей обложки для карточки: 'series' у готовой, путь файла у пересобранной; None, если рисуется по заголовку."""
    pick = (material or {}).get('pick') or {}
    return pick.get('cover_file') and (pick['cover_file'] if pick.get('cover_spec') else 'series')


def cover_jpeg(store, material):
    """Bytes of the series cover, or None when the post has no cover of its own."""
    rel = ((material or {}).get('pick') or {}).get('cover_file')
    return series_file(store, rel).read_bytes() if rel else None


def attachment(store, material):
    rel = ((material or {}).get('pick') or {}).get('attachment')
    if not rel:
        raise KeyError('Файла к посту нет')
    path = series_file(store, rel)
    return {'name': path.name, 'data': 'data:application/pdf;base64,' + base64.b64encode(path.read_bytes()).decode()}


def group(posts):
    """Series blocks for the picks view, in order of the series, posts in their order."""
    blocks = {}
    for m in posts:
        s = m['pick']['series']
        block = blocks.setdefault(s['slug'], {'slug': s['slug'], 'title': s.get('title') or s['slug'], 'note': s.get('note', ''), 'posts': []})
        block['posts'].append(m)
    for block in blocks.values():
        block['posts'].sort(key=lambda m: m['pick']['series'].get('order', 0))
    return sorted(blocks.values(), key=lambda b: b['slug'])


def import_series(store, spec, source_dir):
    """Create the posts of a series once; a post already there (same slug and order) is left as it is.

    spec: {'slug','title','note','langs','posts':[{'order','when','title','body','cover','attachment'?}]}
    cover and attachment are file names in source_dir; they are copied to data/series/<slug>/.
    """
    slug = spec.get('slug', '')
    if not SLUG.fullmatch(slug):
        raise ValueError('Неверное имя серии')
    source_dir = Path(source_dir)
    target = files_dir(store) / slug
    target.mkdir(parents=True, exist_ok=True)
    existing = {m['pick']['series'].get('order'): m['id'] for m in store.list()
                if is_series(m) and m['pick']['series'].get('slug') == slug}
    langs = spec.get('langs') or ['ru']
    made, kept = [], []
    for post in spec['posts']:
        order = int(post['order'])
        if order in existing:
            kept.append(existing[order])
            continue
        pick = {'series': {'slug': slug, 'title': spec.get('title', ''), 'note': spec.get('note', ''),
                           'order': order, 'when': post.get('when', '')},
                'langs': langs}
        for key in ('cover', 'attachment'):
            name = post.get(key)
            if not name:
                continue
            src = source_dir / name
            if not src.is_file():
                raise ValueError('Нет файла ' + name)
            dest = target / src.name
            shutil.copyfile(src, dest)
            pick['cover_file' if key == 'cover' else 'attachment'] = slug + '/' + src.name
        fields = {'title': post['title'].strip(), 'category': post.get('category', CATEGORY), 'body': post['body'].strip(),
                  'origin_url': None, 'notes': spec.get('title', ''), 'pick': pick}
        m = store.create_pick(fields, 'series:' + slug)
        made.append(m['id'])
    return {'created': made, 'kept': kept}

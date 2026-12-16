"""Личное: посты автора для его личного профиля Facebook.

Живут в своей таблице personal_posts, а не среди материалов, поэтому «Подборка», календарь и
утренний отбор их не видят и сами никуда не отправляют. Graph API не публикует в личный профиль
(только на страницы), поэтому перенос в личный Facebook полуавтоматический: редакция копирует текст
и открывает Facebook, автор публикует сам и возвращает ссылку на пост.

На подключённые площадки (Telegram-канал, страница Facebook, Instagram) пост уходит только по кнопке
автора и только туда, куда он отметил: той же отправкой, что и «Подборка» (Application.start_pick_delivery).
"""
import json
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .formatting import markdown_to_plain
from .store import Conflict, now

MAX_TEXT = 63206  # предел Facebook для текста поста
FACEBOOK_HOSTS = ('facebook.com', 'fb.com', 'fb.me')
LANGS = ('ru', 'kk')
COVER_FIELDS = ('h1', 'hero', 'label', 'line', 'h1size', 'hsize', 'accent')


def _body(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Напишите текст поста')
    value = value.strip()
    if len(value) > MAX_TEXT:
        raise ValueError(f'Текст длиннее {MAX_TEXT} знаков, Facebook его не примет')
    return value


def _title(value):
    if value is None:
        return ''
    if not isinstance(value, str) or len(value) > 300:
        raise ValueError('Заголовок: строка до 300 знаков')
    return value.strip()


def _link(value):
    if value in (None, ''):
        return None
    if not isinstance(value, str):
        raise ValueError('Ссылка должна быть строкой')
    value = value.strip()
    parts = urlsplit(value)
    host = (parts.hostname or '').lower()
    if parts.scheme != 'https' or not any(host == h or host.endswith('.' + h) for h in FACEBOOK_HOSTS):
        raise ValueError('Нужна ссылка на пост в Facebook (https://www.facebook.com/…)')
    return value


def _join(title, body, note):
    return '\n\n'.join(x for x in (title.strip(), body.strip(), note or '') if x)


class PersonalPosts:
    def __init__(self, store):
        self.store = store
        self._drawn = {}   # (заголовок, раскладка) -> JPEG нарисованной обложки
        with store.connect() as con:
            con.execute('CREATE TABLE IF NOT EXISTS personal_posts(id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        self._upgrade()

    # --- хранение ---------------------------------------------------------------------------
    def _rows(self):
        with self.store.connect() as con:
            return [json.loads(r[0]) for r in con.execute('SELECT data FROM personal_posts').fetchall()]

    def _upgrade(self):
        """Первые посты хранили готовый текст (text/kk_text); теперь заголовок и текст раздельно по языкам."""
        for post in self._rows():
            if 'body' in post:
                continue
            origin = None
            if post.get('origin'):
                try:
                    origin = self.store.get(post['origin'])
                except KeyError:
                    origin = None
            if origin:
                pick = origin.get('pick') or {}
                fields = {'title': origin['title'], 'body': origin['body'], 'kk_title': pick.get('kk_title') or '',
                          'kk_body': origin.get('kk_body') or '', 'ai_note': True}
            else:
                fields = {'title': '', 'body': post.get('text', ''), 'kk_title': '', 'kk_body': '', 'ai_note': False}
            post.update(fields, langs=['ru', 'kk'] if fields['kk_body'] else ['ru'], deliveries=post.get('deliveries') or {})
            post.pop('text', None);post.pop('kk_text', None)
            with self.store.connect() as con:
                con.execute('UPDATE personal_posts SET data=? WHERE id=?', (json.dumps(post, ensure_ascii=False), post['id']))

    def get(self, id):
        with self.store.connect() as con:
            row = con.execute('SELECT data FROM personal_posts WHERE id=?', (id,)).fetchone()
        if not row:
            raise KeyError(id)
        return json.loads(row[0])

    def _insert(self, post):
        with self.store.connect() as con:
            con.execute('INSERT INTO personal_posts VALUES(?,?)', (post['id'], json.dumps(post, ensure_ascii=False)))
        return post

    def _change(self, id, revision, mutate):
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT data FROM personal_posts WHERE id=?', (id,)).fetchone()
            if not row:
                raise KeyError(id)
            post = json.loads(row[0])
            if revision is not None and revision != post['revision']:
                raise Conflict('Пост изменился в другом окне, обновите страницу')
            mutate(post)
            post['revision'] += 1
            post['updated_at'] = now()
            con.execute('UPDATE personal_posts SET data=? WHERE id=?', (json.dumps(post, ensure_ascii=False), id))
        return post

    # --- вид --------------------------------------------------------------------------------
    def texts(self, post):
        """Готовый текст для личного Facebook: заголовок, текст и строка об ИИ (если пост готовил ИИ)."""
        from .morning import AI_NOTE
        note = post.get('ai_note')
        out = {'ru': _join(post.get('title', ''), markdown_to_plain(post['body']), AI_NOTE['ru'] if note else '')}
        if post.get('kk_body'):
            out['kk'] = _join(post.get('kk_title', ''), markdown_to_plain(post['kk_body']), AI_NOTE['kk'] if note else '')
        return out

    def view(self, post, task=None):
        t = self.texts(post)
        return {**post, 'text': t['ru'], 'kk_text': t.get('kk', ''), 'delivering': task == 'deliver_pick',
                'translating': task == 'translate_personal', 'cover_editable': bool(self._cover_tool(post)),
                'cover_style': self._drawn_style(post), 'cover_chosen': bool(post.get('cover_spec')),
                'cover_outdated': bool(post.get('cover_spec')) and post.get('cover_title') != (post.get('title') or '')}

    def list(self, busy=lambda id: None):
        posts = [self.view(p, busy(p['id'])) for p in self._rows()]
        single = [p for p in posts if not p.get('group')]
        drafts = sorted((p for p in single if p['status'] == 'draft'), key=lambda p: p['updated_at'], reverse=True)
        published = sorted((p for p in single if p['status'] == 'published'), key=lambda p: p['published_at'], reverse=True)
        blocks = {}
        for p in posts:
            g = p.get('group')
            if g:
                blocks.setdefault(g['slug'], {'slug': g['slug'], 'title': g.get('title') or g['slug'], 'note': g.get('note', ''), 'posts': []})['posts'].append(p)
        for b in blocks.values():
            b['posts'].sort(key=lambda p: p['group'].get('order', 0))
        return {'drafts': drafts, 'published': published, 'series': sorted(blocks.values(), key=lambda b: b['slug'])}

    # --- правка -----------------------------------------------------------------------------
    def create(self, body, title=''):
        from .posters import assign, used
        stamp, id = now(), str(uuid.uuid4())
        return self._insert({'id': id, 'revision': 1, 'status': 'draft', 'cover_style': assign(id, used(self.store)), 'title': _title(title), 'body': _body(body),
                             'kk_title': '', 'kk_body': '', 'langs': ['ru'], 'ai_note': False, 'deliveries': {},
                             'cover': None, 'attachment': None, 'group': None, 'origin': None,
                             'created_at': stamp, 'updated_at': stamp, 'published_at': None, 'url': None})

    def edit(self, id, revision, fields):
        """Правка из редактора «Библиотеки»: заголовок и текст на русском, по желанию и на казахском.
        Текст может прийти с разметкой редактора (жирный, списки): площадки получают его обычным текстом."""
        if not isinstance(fields, dict) or not fields or set(fields) - {'title', 'body', 'kk_title', 'kk_body'}:
            raise ValueError('Править можно заголовок и текст поста')
        clean = {}
        if 'title' in fields:
            clean['title'] = _title(fields['title'])
        if 'body' in fields:
            clean['body'] = _body(fields['body'])
        if 'kk_title' in fields:
            clean['kk_title'] = _title(fields['kk_title'])
        if 'kk_body' in fields:
            kk = fields['kk_body']
            if kk is not None and not isinstance(kk, str):
                raise ValueError('Казахский текст должен быть строкой')
            clean['kk_body'] = (kk or '').strip()

        changed = {}

        def mutate(post):
            if post['status'] != 'draft':
                raise ValueError('Опубликованный в личном Facebook пост правится в самом Facebook')
            changed['ru'] = any(k in clean and clean[k] != (post.get(k) or '') for k in ('title', 'body'))
            changed['kk'] = any(k in clean and clean[k] != (post.get(k) or '') for k in ('kk_title', 'kk_body'))
            had_kk = bool(post.get('kk_body'))
            post.update(clean)
            if not post.get('kk_body'):
                post['langs'] = ['ru']
            elif not had_kk:
                post['langs'] = ['ru', 'kk']   # казахский текст появился: по умолчанию пост уходит на двух языках
        result = self._change(id, revision, mutate)
        # Русский поправлен, казахский автор не трогал: перевод надо обновить (как в «Подборке»).
        result['needs_translation'] = bool(changed.get('ru') and not changed.get('kk'))
        return result

    def set_translation(self, id, source, kk_title, kk_body):
        """Записать перевод, только если русский текст с тех пор не менялся (иначе перевод устарел)."""
        def mutate(post):
            if (post.get('title') or '', post['body']) != source:
                raise Conflict('Русский текст изменился, перевожу заново')
            post.update(kk_title=kk_title, kk_body=kk_body, translation={'status': 'done', 'at': now()})
            if 'kk' not in (post.get('langs') or []):
                post['langs'] = ['ru', 'kk']
        return self._change(id, None, mutate)

    def set_translation_error(self, id, error):
        def mutate(post):
            post['translation'] = {'status': 'failed', 'error': error, 'at': now()}
        return self._change(id, None, mutate)

    def set_langs(self, id, langs):
        if not isinstance(langs, list) or 'ru' not in langs or set(langs) - set(LANGS):
            raise ValueError('Язык поста: русский или русский и казахский')
        langs = [l for l in LANGS if l in langs]

        def mutate(post):
            if 'kk' in langs and not post.get('kk_body'):
                raise ValueError('Казахского текста у поста нет')
            post['langs'] = langs
        return self._change(id, None, mutate)

    def mark_published(self, id, revision, url=None):
        url = _link(url)

        def mutate(post):
            if post['status'] == 'published' and not url:
                raise ValueError('Пост уже отмечен опубликованным')
            if post['status'] != 'published':
                post['published_at'] = now()
            post['status'] = 'published'
            post['url'] = url or post.get('url')
        return self._change(id, revision, mutate)

    def back_to_draft(self, id, revision):
        def mutate(post):
            post.update(status='draft', published_at=None, url=None)
        return self._change(id, revision, mutate)

    def delete(self, id, revision):
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT data FROM personal_posts WHERE id=?', (id,)).fetchone()
            if not row:
                raise KeyError(id)
            if json.loads(row[0])['revision'] != revision:
                raise Conflict('Пост изменился в другом окне, обновите страницу')
            con.execute('DELETE FROM personal_posts WHERE id=?', (id,))
        return {'deleted': id}

    # --- площадки ---------------------------------------------------------------------------
    def as_material(self, id):
        """Пост в виде материала «Подборки»: так его понимает общая отправка start_pick_delivery."""
        post = self.get(id)
        return {'id': post['id'], 'title': post.get('title') or '', 'body': markdown_to_plain(post['body']),
                'kk_body': markdown_to_plain(post.get('kk_body') or ''),
                'no_ai_note': not post.get('ai_note'),
                'pick': {'kk_title': post.get('kk_title') or '', 'langs': post.get('langs') or ['ru'],
                         'deliveries': post.get('deliveries') or {}, 'cover_file': post.get('cover'),
                         'cover': post.get('cover_style')}}

    def set_delivery(self, id, platform, record):
        def mutate(post):
            post['deliveries'] = {**(post.get('deliveries') or {}), platform: {**record, 'at': now()}}
        return self._change(id, None, mutate)

    def retry_delivery(self, id, platform):
        def mutate(post):
            d = dict(post.get('deliveries') or {})
            done = d.get(platform) or {}
            if done.get('status') == 'published' and (done.get('comment') or {}).get('status') == 'failed':
                return              # пост вышел, повторяется только казахский комментарий
            if done.get('status') in ('published', 'unknown'):
                raise ValueError('Туда пост уже ушёл, повторно не отправляю')
            d.pop(platform, None);post['deliveries'] = d
        return self._change(id, None, mutate)

    # --- файлы серии ------------------------------------------------------------------------
    def _series_file(self, rel):
        from .series import series_file
        return series_file(self.store, rel)

    def _drawn_style(self, post):
        """Раскладка нарисованной обложки; None, если у поста своя обложка или нет заголовка."""
        from .cover import clean_title, style_of
        if post.get('cover') or not clean_title(post.get('title')):
            return None
        return style_of({'id': post['id'], 'pick': {'cover': post.get('cover_style')}})

    def cover(self, id):
        """Обложка поста как data URL: свой файл (data/series) или нарисованная по заголовку.
        Нарисованная та же, что уйдёт на площадки: отправка берёт заголовок и раскладку отсюда же."""
        import base64
        post = self.get(id)
        style = self._drawn_style(post)
        if style:
            from .cover import render_cover
            key = (post['title'], style)
            jpeg = self._drawn.get(key)
            if jpeg is None:
                jpeg = render_cover(post['title'], style=style)
                if len(self._drawn) >= 24:
                    self._drawn.clear()
                self._drawn[key] = jpeg
            name = 'oblozhka.jpg'
        else:
            path = self._series_file(post.get('cover'))
            name, jpeg = path.name, path.read_bytes()
        return {'id': id, 'name': name, 'title': post.get('title') or '', 'style': style,
                'image': 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode()}

    # --- пересборка обложки (posters.py) ------------------------------------------------------
    @staticmethod
    def _cover_open(post):
        if post['status'] != 'draft':
            raise ValueError('Обложка меняется только у черновика: верните пост в черновики')

    def cover_form(self, id):
        from .posters import form
        post = self.get(id)
        params = None
        if self._cover_tool(post):
            params = self._run_tool(post, ['show', self._cover_key(post)[1]])
        return {'fields': form(post.get('title'), post.get('cover_spec'), params), 'chosen': bool(post.get('cover_spec'))}

    def cover_options(self, id, data):
        from .posters import options
        self._cover_open(self.get(id))
        return options(self.store, id, data)

    def choose_cover(self, id, revision, spec):
        from .posters import chosen
        post = self.get(id)
        self._cover_open(post)
        if revision != post['revision']:
            raise Conflict('Пост изменился в другом окне, обновите страницу')
        new = chosen(self.store, id, {**post, 'cover_file': post.get('cover')}, post.get('title') or '', spec)
        new['cover'] = new.pop('cover_file')

        def mutate(current):
            self._cover_open(current)
            current.update(new)
        return self.view(self._change(id, revision, mutate))

    def restore_cover(self, id, revision):
        def mutate(post):
            self._cover_open(post)
            if not post.pop('cover_spec', None):
                raise ValueError('Обложку этого поста не пересобирали')
            post['cover'] = post.pop('cover_before', None)
            post.pop('cover_title', None)
        return self.view(self._change(id, revision, mutate))

    def attachment(self, id):
        import base64
        path = self._series_file(self.get(id).get('attachment'))
        return {'name': path.name, 'data': 'data:application/pdf;base64,' + base64.b64encode(path.read_bytes()).decode()}

    @staticmethod
    def _cover_key(post):
        """(папка в data/series, ключ для сборщика): у поста серии — серия и номер, у отдельного — папка файла и id."""
        if post.get('cover_spec'):
            return None, None       # обложка пересобрана: сборщик серии её не трогает
        g = post.get('group') or {}
        if g.get('slug'):
            return g['slug'], str(g.get('order', 0))
        folder, _, name = (post.get('cover') or '').partition('/')
        return (folder, post['id']) if name else (None, None)

    def _cover_tool(self, post):
        """Сборщик обложек: data/series/<папка>/series.json → cover_tool (скрипт серии или отдельных плакатов)."""
        from .series import files_dir
        slug, _ = self._cover_key(post)
        if not slug or not post.get('cover'):
            return None
        conf = files_dir(self.store) / slug / 'series.json'
        try:
            tool = Path(json.loads(conf.read_text(encoding='utf-8'))['cover_tool'])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return tool if tool.is_file() else None

    def _run_tool(self, post, args, stdin=''):
        tool = self._cover_tool(post)
        if not tool:
            raise ValueError('У этого поста обложку пересобрать нельзя: нет сборщика серии')
        try:
            done = subprocess.run([sys.executable, '-I', str(tool), *args], input=stdin, capture_output=True,
                                  text=True, timeout=180, cwd=str(tool.parent))
        except subprocess.TimeoutExpired:
            raise ValueError('Обложка собиралась слишком долго, попробуйте ещё раз')
        if done.returncode != 0:
            raise ValueError((done.stderr or done.stdout).strip().splitlines()[-1] if (done.stderr or done.stdout).strip() else 'Обложка не собралась')
        return json.loads(done.stdout)

    def cover_params(self, id):
        post = self.get(id)
        params = self._run_tool(post, ['show', self._cover_key(post)[1]])
        return {k: params[k] for k in COVER_FIELDS if k in params} | {'kind': params.get('kind')}

    def rebuild_cover(self, id, changes):
        """Пересобрать обложку с правками; прежняя остаётся рядом как <имя>.prev.jpg."""
        if not isinstance(changes, dict) or set(changes) - set(COVER_FIELDS):
            raise ValueError('Менять можно заголовок, число, подпись, строку, размеры и цвет')
        post = self.get(id)
        if not self._cover_tool(post):
            raise ValueError('У этого поста обложку пересобрать нельзя: нет сборщика серии')
        path = self._series_file(post['cover'])
        fresh = path.with_name(path.stem + '.new.jpg')
        params = self._run_tool(post, ['build', self._cover_key(post)[1], str(fresh)], json.dumps(changes, ensure_ascii=False))
        path.replace(path.with_name(path.stem + '.prev.jpg')) if path.exists() else None
        fresh.replace(path)
        self._change(id, None, lambda p: None)   # новая ревизия: карточки перечитают обложку
        return {k: params[k] for k in COVER_FIELDS if k in params} | {'kind': params.get('kind')}

    # --- перенос серии ----------------------------------------------------------------------
    def import_series(self, slug):
        """Перенести серию из «Подборки» в «Личное»: посты создаются один раз (по id исходника),
        исходные материалы уходят в архив и из «Подборки» пропадают."""
        from .series import is_series
        sources = sorted((m for m in self.store.list() if is_series(m) and m['pick']['series'].get('slug') == slug),
                         key=lambda m: m['pick']['series'].get('order', 0))
        if not sources:
            raise ValueError('Серии ' + slug + ' нет в «Подборке»')
        done = {p.get('origin') for p in self._rows()}
        for m in sources:
            if m['id'] not in done and (m['status'] == 'approved' or (m['pick'].get('deliveries') or {}) or m['pick'].get('plan_at')):
                raise ValueError('Пост «' + m['title'] + '» уже опубликован или запланирован, сначала снимите это в «Подборке»')
        created, archived = 0, 0
        for m in sources:
            if m['id'] not in done:
                s, pick, stamp = m['pick']['series'], m['pick'], now()
                kk = m.get('kk_body') or ''
                self._insert({'id': str(uuid.uuid4()), 'revision': 1, 'status': 'draft', 'origin': m['id'],
                              'title': m['title'], 'body': m['body'], 'kk_title': pick.get('kk_title') or '', 'kk_body': kk,
                              'langs': ['ru', 'kk'] if kk else ['ru'], 'ai_note': True, 'deliveries': {},
                              'cover': pick.get('cover_file'), 'attachment': pick.get('attachment'),
                              'group': {'slug': slug, 'title': s.get('title', ''), 'note': s.get('note', ''), 'order': s.get('order', 0), 'when': s.get('when', '')},
                              'created_at': stamp, 'updated_at': stamp, 'published_at': None, 'url': None})
                created += 1
            if not m.get('archived_at'):
                self.store.archive(m['id'], m['revision'], True)
                archived += 1
        return {'created': created, 'archived': archived}

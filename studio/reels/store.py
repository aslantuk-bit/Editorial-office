"""Хранение ролика: своя таблица reels, чтобы правка ролика не меняла ревизию поста."""
import hashlib
import json
import re
import shutil
from pathlib import Path

from ..store import Conflict, now

KINDS = ('pick', 'personal')
STATUSES = ('empty', 'scripting', 'script', 'rendering', 'draft', 'final', 'planned', 'published',
            'failed', 'waiting_date')
_TOKEN = re.compile(r'[A-Za-z0-9_-]+')


def _key(kind, owner_id):
    if kind not in KINDS:
        raise ValueError('Неизвестный вид поста')
    if not isinstance(owner_id, str) or not _TOKEN.fullmatch(owner_id):
        raise ValueError('Неверный номер поста')
    return f'{kind}:{owner_id}'


def _bare(script):
    """Сцены без озвучиваемого текста speech: он производный от voice и на видео не влияет."""
    scenes = script.get('scenes') if isinstance(script, dict) else None
    if isinstance(scenes, list):
        return [{k: v for k, v in s.items() if k != 'speech'} if isinstance(s, dict) else s for s in scenes]
    return scenes


def _fingerprint(script):
    """Весь сценарий, кроме speech: добавление озвучиваемого текста версию ролика не меняет."""
    if isinstance(script, dict) and isinstance(script.get('scenes'), list):
        script = {**script, 'scenes': _bare(script)}
    return json.dumps(script, sort_keys=True)


def scenes_hash(script):
    """Отпечаток сцен без подписи: от него зависит видео, подпись в него не входит."""
    scenes = _bare(script)
    return hashlib.sha256(json.dumps(scenes, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]


class ReelStore:
    def __init__(self, store):
        self.store = store
        with store.connect() as con:
            con.execute('CREATE TABLE IF NOT EXISTS reels(key TEXT PRIMARY KEY, data TEXT NOT NULL)')

    def get(self, kind, owner_id):
        key = _key(kind, owner_id)
        with self.store.connect() as con:
            row = con.execute('SELECT data FROM reels WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def all(self):
        with self.store.connect() as con:
            return [json.loads(r[0]) for r in con.execute('SELECT data FROM reels ORDER BY key')]

    def create(self, kind, owner_id, look='static'):
        key = _key(kind, owner_id)
        reel = {'kind': kind, 'owner_id': owner_id, 'status': 'empty', 'revision': 1, 'script': None,
                'built': None, 'voice': None, 'look': look, 'plan_at': None, 'deliveries': {}, 'error': None,
                'created_at': now()}
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            if con.execute('SELECT 1 FROM reels WHERE key=?', (key,)).fetchone():
                raise Conflict('Ролик уже создан')
            con.execute('INSERT INTO reels(key, data) VALUES(?, ?)', (key, json.dumps(reel, ensure_ascii=False)))
        return reel

    def change(self, kind, owner_id, revision, mutate):
        key = _key(kind, owner_id)
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT data FROM reels WHERE key=?', (key,)).fetchone()
            if not row:
                raise KeyError(key)
            reel = json.loads(row[0])
            if revision is not None and revision != reel['revision']:
                raise Conflict('Ролик изменился в другом окне, обновите страницу')
            before = _fingerprint(reel['script'])
            mutate(reel)
            if _fingerprint(reel['script']) != before:
                reel['revision'] += 1
            con.execute('UPDATE reels SET data=? WHERE key=?', (json.dumps(reel, ensure_ascii=False), key))
        return reel

    def set_script(self, kind, owner_id, revision, script):
        def mutate(reel):
            reel['script'] = script
        return self.change(kind, owner_id, revision, mutate)

    def set_look(self, kind, owner_id, look):
        def mutate(reel):
            reel['look'] = look
        return self.change(kind, owner_id, None, mutate)

    def set_built(self, kind, owner_id, built):
        def mutate(reel):
            reel['built'] = built
        return self.change(kind, owner_id, None, mutate)

    def set_status(self, kind, owner_id, status, error=None):
        if status not in STATUSES:
            raise ValueError('Неизвестный статус ролика')

        def mutate(reel):
            reel['status'] = status
            reel['error'] = error
        return self.change(kind, owner_id, None, mutate)

    def set_delivery(self, kind, owner_id, platform, record):
        def mutate(reel):
            reel['deliveries'][platform] = record
        return self.change(kind, owner_id, None, mutate)

    def delete(self, kind, owner_id):
        key = _key(kind, owner_id)
        with self.store.connect() as con:
            con.execute('DELETE FROM reels WHERE key=?', (key,))
        # папка с озвучкой и видео — только внутри корня роликов (имя проверено в _key)
        path = self._root() / f'{kind}-{owner_id}'
        if path.is_dir() and not path.is_symlink() and path.parent == self._root():
            shutil.rmtree(path, ignore_errors=True)

    def _root(self):
        return Path(self.store.path).parent / 'reels'

    def dir(self, kind, owner_id):
        _key(kind, owner_id)
        path = self._root() / f'{kind}-{owner_id}'
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def stale(reel, voice_sig=None):
        """Видео устарело, если изменились сцены, оформление или голос/скорость (voice_sig — подпись текущего голоса);
        правка одной подписи платную пересборку не требует."""
        built = reel.get('built')
        if not built:
            return False
        if (built.get('look') or 'static') != (reel.get('look') or 'static'):
            return True
        if voice_sig and built.get('voice_sig') and built['voice_sig'] != voice_sig:
            return True
        if built.get('scenes_hash'):
            return built['scenes_hash'] != scenes_hash(reel.get('script'))
        return built.get('script_revision') != reel['revision']      # запись без отпечатка (старая сборка)

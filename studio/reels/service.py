"""Ролик поста: задания (сценарий, сборка), правка автора и выдача файлов плееру."""
import logging
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from ..personal import markdown_to_plain
from ..credentials import Keychain
from ..store import Conflict, now
from . import script as script_mod
from . import speech as speech_mod
from .check import check_script
from .render import render as render_video
from .store import ReelStore, scenes_hash
from .looks import LOOKS, LOOK_NAMES
from .templates import style_for
from .voice import (AppleVoice, DraftVoice, ElevenLabsVoice, apple_voices, DEFAULT_SPEED, valid_speed, voice_signature, _to_wav, SILERO_DEFAULT, SILERO_VOICES, SileroVoice, silero_health,
                    valid_voice_id, voice_scenes)

TASKS = ('reel_script', 'reel_render')
SECRET_ID = 'reels-elevenlabs'
NO_VOICE = 'Подключите голос в «Настройках»'
SAMPLE_PHRASE = 'Чем выше зарплата, тем меньше доля налогов'
SAMPLE_COUNT = 4
TYPES = {'video': 'video/mp4', 'poster': 'image/jpeg'}
PLATFORMS = ('instagram', 'facebook', 'telegram')
COMMENT_PLATFORMS = ('instagram', 'facebook')
NUMBERS_BROKEN = 'Перевод исказил числа'
INTERRUPTED = 'Сборка прервана перезапуском'
BUSY = ('scripting', 'rendering')
PUBLISHED = 'Ролик уже опубликован'
IG_POLLS, IG_POLL_GAP = 20, 30     # 20 × 30 с — столько же, сколько клиент ждёт обработки видео
IG_NOT_PROCESSED = 'Instagram не обработал видео'
NO_CONSENT = ('Модель сценария роликов облачная, а разрешения на облако нет. '
              'Отметьте «Готовить выпуск автоматически» в расписании и подтвердите облачную модель для Reels.')
NO_PLATFORMS = 'Подключите Instagram или страницу Facebook в «Настройках»'
SCRIPT_ERRORS = 'Исправьте ошибки в сценарии'
UNPLANNED = 'Ролик снят с плана: сценарий не прошёл проверку'
log = logging.getLogger('studio.reels')
_CONSENT_ERRORS = ('Передача этого материала в облако', 'Облачное подключение или его ключ изменились')


class Served:
    """Ответ с телом-файлом: обработчик отдаёт его как есть, вместе с заголовками диапазона."""

    def __init__(self, status, body, ctype, headers=None):
        self.status, self.body, self.ctype, self.headers = status, body, ctype, headers or {}


def _range(header, size):
    """('bytes=a-b' | 'a-' | '-n') -> (start, end) включительно; None — диапазон неверен."""
    m = re.fullmatch(r'bytes=(\d*)-(\d*)', (header or '').strip())
    if not m or not (m.group(1) or m.group(2)) or size == 0:
        return None
    if not m.group(1):
        n = int(m.group(2))
        return (max(size - n, 0), size - 1) if n else None
    start = int(m.group(1))
    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    return (start, end) if start <= end and start < size else None


class Reels:
    def __init__(self, app):
        self.app = app
        self.store = ReelStore(app.store)
        # подменяются в тестах: сеть, голос и Chrome там не нужны
        self.write_script = script_mod.write_script
        self.fill_speech = speech_mod.fill_speech       # числа словами для диктора; в тестах подставная
        self.draft_voice = DraftVoice
        self.render = render_video
        self.secrets = Keychain()
        self.voice_transport = None      # None — настоящая сеть; в тестах подставной
        self.apple_voice = AppleVoice       # фабрика голоса macOS; в тестах подставная
        self.apple_list = apple_voices      # установленные русские голоса macOS
        self.silero_transport = None     # None — служба Silero на этом Mac; в тестах подставной
        self.sleep = time.sleep          # ожидание ответа площадки; в тестах без пауз
        self.translate = self._translate_kk
        try:    # задания перезапуском уже сняты: ролик не должен остаться «в работе» навсегда
            for reel in self.store.all():
                if reel.get('status') in BUSY:
                    self._orphan(reel['kind'], reel['owner_id'])
        except Exception:
            pass

    def _orphan(self, kind, owner_id):
        """Ролик «пишется/собирается», а задания нет: сбой со сценарием на месте. Возвращает запись."""
        def mutate(r):
            if r.get('status') in BUSY and not self.app.store.active_job('reel:' + owner_id):
                r.update(status='failed', error=INTERRUPTED)
        return self.store.change(kind, owner_id, None, mutate)

    # --- пост ---------------------------------------------------------------------------------
    def owner(self, kind, owner_id):
        if kind == 'pick':
            m = self.app.store.get(owner_id)
            pick = m.get('pick')
            if not pick or m.get('archived_at'):
                raise KeyError(owner_id)
            return {'title': m.get('title') or '', 'body': m.get('body') or '', 'kk_body': m.get('kk_body') or '',
                    'series': (pick.get('series') or {}).get('title') or None, 'ai_note': True,
                    'cover': pick.get('cover'), 'published_at': pick.get('published_at'),
                    'plan_at': pick.get('plan_at')}
        if kind == 'personal':
            p = self.app.personal.get(owner_id)
            group = p.get('group') or {}
            return {'title': p.get('title') or '', 'body': markdown_to_plain(p.get('body') or ''),
                    'kk_body': markdown_to_plain(p.get('kk_body') or ''),
                    'series': (group.get('title') or group.get('slug') or None) if group else None,
                    'ai_note': bool(p.get('ai_note')), 'cover': p.get('cover'),
                    'published_at': p.get('published_at'), 'plan_at': p.get('plan_at')}
        raise KeyError(kind)

    # --- вид ----------------------------------------------------------------------------------
    def view(self, kind, owner_id):
        reel = self.store.get(kind, owner_id)
        if reel is None:
            return {'kind': kind, 'owner_id': owner_id, 'status': 'empty', 'revision': 0, 'script': None,
                    'built': None, 'error': None, 'check': [], 'warnings': [], 'stale': False, 'busy': None,
                    'video_url': None, 'poster_url': None, 'can_publish': False}
        job = self.app.store.active_job('reel:' + owner_id)
        if reel.get('status') in BUSY and not job:
            reel = self._orphan(kind, owner_id)
            job = self.app.store.active_job('reel:' + owner_id)
        base = f'/api/reels/{kind}/{owner_id}'
        built = reel.get('built')
        v = f'?v={reel["revision"]}'
        stale = self.is_stale(reel)
        conflict = False
        if reel.get('plan_at') and reel.get('status') in ('planned', 'waiting_date'):
            try:
                conflict = (self.app.plan.reel_conflict(kind, owner_id, reel['plan_at'])
                            and reel.get('same_day_confirmed') != reel['plan_at'][:10])
            except Exception:
                conflict = False
        can_publish = bool(built) and built.get('voice') == 'neural' and not stale
        if can_publish and not job and reel.get('status') in ('final', 'failed'):
            reel = self._fresh_suggestion(kind, owner_id, reel)
        post_today = False
        if can_publish:      # ручная публикация «сейчас»: сегодня по этому посту уже есть пост (для предупреждения об Instagram)
            try:
                from ..plan import local_now
                post_today = local_now().date().isoformat() in self.app.plan.post_facts(kind, owner_id)
            except Exception:
                post_today = False
        return {**reel, 'look': reel.get('look') if reel.get('look') in LOOKS else 'static',
                'check': reel.get('check') or [], 'same_day': conflict, 'stale': stale, 'busy': (job or {}).get('task'),
                'can_publish': can_publish, 'post_today': post_today,
                'video_url': f'{base}/video{v}' if built else None,
                'poster_url': f'{base}/poster{v}' if built else None}

    def list_view(self, kind, owner_id):
        """Ролик для списков: без полного сценария; сбой чтения не ломает страницу."""
        try:
            v = self.view(kind, owner_id)
            v['check_count'] = len(v.pop('check', None) or [])
            v['has_script'] = bool(v.pop('script', None))
            return v
        except Exception as e:
            log.warning('list_view %s/%s: %s', kind, owner_id, type(e).__name__)
            v = {'kind': kind, 'owner_id': owner_id, 'status': 'empty', 'revision': 0, 'built': None,
                 'error': 'Ролик не читается', 'check_count': 0, 'has_script': False, 'stale': False, 'busy': None,
                 'video_url': None, 'poster_url': None, 'can_publish': False}
            return v

    def lists(self, kind, posts):
        for p in posts:
            p['reel'] = self.list_view(kind, p['id'])

    # --- задания ------------------------------------------------------------------------------
    def _job(self, owner_id, task, message):
        job = dict(id=uuid.uuid4().hex, material_id='reel:' + owner_id, task=task, status='queued',
                   message=message, created_at=now(), error=None)
        self.app.store.reserve_job('reel:' + owner_id, job)
        return job

    @contextmanager
    def _reserved(self, job):
        """Задание занято, а дальше что-то сорвалось до запуска: закрываем его как неудавшееся, а не оставляем в очереди."""
        try:
            yield
        except BaseException as e:
            try:
                self._finish(job, status='failed', error=str(e) if isinstance(e, (ValueError, Conflict)) and str(e)
                             else 'Не удалось запустить работу над роликом')
            except Exception:
                pass
            raise

    def _finish(self, job, **fields):
        job.update(fields)
        self.app.store.job(job['id'], job)

    def _not_published(self, kind, owner_id):
        reel = self.store.get(kind, owner_id)
        if reel and reel.get('status') == 'published':
            raise ValueError(PUBLISHED)
        return reel

    def _add_speech(self, script, models):
        """Озвучиваемый текст сцен с числами словами; сбой — предупреждение, а не ошибка сценария."""
        try:
            return self.fill_speech(script, models)
        except Exception:
            return script, [{'scene': -1, 'error': 'Озвучка по цифрам: числа словами подготовить не удалось'}]

    def start_make(self, kind, owner_id):
        self.owner(kind, owner_id)
        before = (self._not_published(kind, owner_id) or {}).get('status')
        try:    # разрешение на облако — то же, что у расписания (в его форме теперь и модель роликов)
            models = self.app.reel_models()
        except ValueError as e:
            if str(e).startswith(_CONSENT_ERRORS):
                raise ValueError(NO_CONSENT) from None
            raise
        job = self._job(owner_id, 'reel_script', 'Пишу сценарий ролика')
        with self._reserved(job):
            try:
                self.store.create(kind, owner_id, self.default_look())
            except Conflict:
                pass

        def execute():
            job['status'] = 'running'
            self.app.store.job(job['id'], job)
            try:
                self.store.set_status(kind, owner_id, 'scripting')
                post = self.owner(kind, owner_id)
                script = self.write_script({k: post[k] for k in ('title', 'body', 'kk_body', 'series', 'ai_note')}, models)
                problems = [] if script.get('checked') is True else self._problems(script, post)
                script = {**script, 'checked': not problems}
                warns = []
                if not problems:
                    script, warns = self._add_speech(script, models)
                self.store.change(kind, owner_id, None, lambda r: r.update(script=script, check=problems, warnings=warns))
                self.store.set_status(kind, owner_id, 'script')
            except Exception as e:
                text = str(e) if isinstance(e, ValueError) else 'Сценарий не получился'
                if before == 'planned':
                    self._unplan(kind, owner_id, 'failed')
                else:
                    self._fail(kind, owner_id, job, text)
                    return
                self._finish(job, status='failed', error=UNPLANNED)
                return
            if problems:     # модель не справилась и со второй попытки: сценарий у автора, ошибки под сценами
                if before == 'planned':
                    self._unplan(kind, owner_id, 'script')
                self._finish(job, status='done', message='Сценарий нужно поправить')
                return
            self._render(kind, owner_id, job, 'draft', before)
        self._submit(job, execute)
        return job

    def _unplan(self, kind, owner_id, status, text=UNPLANNED):
        """Запланированный ролик остался без годного сценария: с плана он снят, причина видна автору."""
        def mutate(r):
            for k in ('plan_at', 'same_day_confirmed', 'dispatched_at', 'suggest_at'):
                r[k] = None
            r['status'], r['error'] = status, text
        try:
            self.store.change(kind, owner_id, None, mutate)
        except KeyError:
            pass

    def _submit(self, job, fn, *args):
        with self._reserved(job):
            self.app.reel_executor.submit(fn, *args)

    def start_render(self, kind, owner_id, voice):
        if voice not in ('draft', 'neural'):
            raise ValueError('Неизвестный голос')
        if voice == 'neural':
            self.neural_voice()
        self.owner(kind, owner_id)
        reel = self._not_published(kind, owner_id)
        if not reel or not reel.get('script'):
            raise ValueError('Сначала нужен сценарий')
        if reel.get('check'):
            raise ValueError(SCRIPT_ERRORS)
        job = self._job(owner_id, 'reel_render', 'Собираю ролик')
        self._submit(job, self._render, kind, owner_id, job, voice)
        return job

    # --- голос ElevenLabs ---------------------------------------------------------------------
    def is_stale(self, reel):
        """Устарел ли ролик: сцены изменены либо сменились голос, движок или скорость с момента сборки."""
        built = reel.get('built') or {}
        sig = None
        if built.get('voice_sig'):
            try:
                engine = self.neural_voice() if built.get('voice') == 'neural' else self.draft_voice()
                engine.speed = self.speed()
                sig = voice_signature(engine)
            except Exception:
                sig = None       # голос сейчас недоступен: сравнить нечего
        return ReelStore.stale(reel, sig)

    def speed(self):
        """Скорость речи, общая для всех голосов (reels_voice.speed); пока не задана или при порче настроек — 1,15."""
        chosen = self.app.store.setting('reels_voice')
        try:
            return valid_speed(chosen.get('speed', DEFAULT_SPEED))
        except (ValueError, AttributeError):
            return DEFAULT_SPEED

    def chosen_voice(self):
        """Выбранный голос; пока ничего не настроено — Silero aidar. Прежние настройки без engine — ElevenLabs."""
        chosen = self.app.store.setting('reels_voice')
        chosen = chosen if isinstance(chosen, dict) else {}
        engine = chosen.get('engine') or ('elevenlabs' if chosen.get('voice_id') else 'silero')
        if engine == 'silero':
            name = chosen.get('voice_id') if chosen.get('voice_id') in SILERO_VOICES else SILERO_DEFAULT
            return {'engine': 'silero', 'voice_id': name, 'name': name}
        if engine == 'apple':
            return {'engine': 'apple', 'voice_id': str(chosen.get('voice_id') or ''), 'name': str(chosen.get('name') or '')}
        return {**{k: v for k, v in chosen.items() if k != 'speed'}, 'engine': 'elevenlabs'}

    def _store_choice(self, chosen):
        self.app.store.set_setting('reels_voice', {**chosen, 'speed': self.speed()})

    def neural_voice(self):
        """Чистовой голос: Silero или голос macOS (без ключа) либо ElevenLabs с ключом из связки; иначе ValueError."""
        chosen = self.chosen_voice()
        if chosen['engine'] == 'silero':
            voice = SileroVoice(chosen['voice_id'], transport=self.silero_transport)
        elif chosen['engine'] == 'apple':
            if not any(v['id'] == chosen['voice_id'] and v['name'] == chosen['name'] for v in self.apple_list()):
                raise ValueError('Голос macOS не найден — выберите голос в «Настройках»')
            voice = self.apple_voice(chosen['name'])
        else:
            key = self.secrets.get(SECRET_ID)
            if not key or not valid_voice_id(chosen.get('voice_id')):
                raise ValueError(NO_VOICE)
            voice = ElevenLabsVoice(key, chosen['voice_id'], self.voice_transport)
        voice.speed = self.speed()
        return voice

    def voice_state(self):
        chosen = self.chosen_voice()
        return {'engine': chosen['engine'],
                'speed': self.speed(),
                'key_present': bool(self.secrets.get(SECRET_ID)),
                'voice': chosen if chosen.get('voice_id') else None,
                'voices': self.app.store.setting('reels_voice_list', []),
                'silero': silero_health(self.silero_transport),
                'apple': {'voices': self.apple_list()}}

    def set_speed(self, value):
        speed = valid_speed(value)
        chosen = self.app.store.setting('reels_voice')
        chosen = dict(chosen) if isinstance(chosen, dict) and chosen else self.chosen_voice()
        chosen['speed'] = speed
        self.app.store.set_setting('reels_voice', chosen)
        return self.voice_state()

    def save_key(self, key):
        if not isinstance(key, str) or not key.strip() or len(key.strip()) > 200 \
                or not key.strip().isascii() or not key.strip().isprintable() or ' ' in key.strip():
            raise ValueError('Ключ введён неверно')
        self.secrets.set(SECRET_ID, key.strip())
        return {'key_present': True}

    def samples_dir(self):
        path = Path(self.app.store.path).parent / 'reels' / 'samples'
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start_samples(self):
        key = self.secrets.get(SECRET_ID)
        if not key:
            raise ValueError(NO_VOICE)
        job = self._job('voice-samples', 'reel_voice_samples', 'Готовлю образцы голосов')

        def execute():
            job['status'] = 'running'
            self.app.store.job(job['id'], job)
            try:
                api = ElevenLabsVoice(key, '', self.voice_transport)
                found = api.voices()[:SAMPLE_COUNT]
                if not found:
                    raise ValueError('Подходящих голосов не нашлось')
                folder = self.samples_dir()
                for v in found:
                    audio = ElevenLabsVoice(key, v['id'], self.voice_transport).speak(SAMPLE_PHRASE)
                    tmp = folder / f'.{v["id"]}.part'
                    tmp.write_bytes(audio)
                    tmp.replace(folder / f'{v["id"]}.mp3')
                self.app.store.set_setting('reels_voice_list', found)
                self._finish(job, status='done', message='Готово')
            except Exception as e:
                self._finish(job, status='failed', error=str(e) if isinstance(e, ValueError) else 'Голос не получился')
        self.app.reel_executor.submit(execute)
        return job

    def choose_voice(self, voice_id, engine=None):
        if engine == 'silero':
            if voice_id not in SILERO_VOICES:
                raise ValueError('Неверный голос')
            self._store_choice({'engine': 'silero', 'voice_id': voice_id, 'name': voice_id})
            return self.voice_state()
        if engine == 'apple':
            for v in self.apple_list():
                if v['id'] == voice_id:
                    self._store_choice({'engine': 'apple', 'voice_id': v['id'], 'name': v['name']})
                    return self.voice_state()
            raise ValueError('Неверный голос')
        if engine not in (None, 'elevenlabs'):
            raise ValueError('Неизвестный движок голоса')
        if not valid_voice_id(voice_id):
            raise ValueError('Неверный голос')
        for v in self.app.store.setting('reels_voice_list', []):
            if v['id'] == voice_id:
                chosen = {'engine': 'elevenlabs', 'voice_id': voice_id, 'name': v['name']}
                self._store_choice(chosen)
                return self.voice_state()
        raise ValueError('Сначала послушайте голоса')

    def silero_sample(self, name):
        path = self.samples_dir() / f'silero-{name}.wav'
        if not path.is_file():
            tmp = path.with_name(f'.{path.name}.part')
            try:
                tmp.write_bytes(SileroVoice(name, transport=self.silero_transport).speak(SAMPLE_PHRASE))
                tmp.replace(path)
            except OSError:
                raise ValueError('Образец не получился') from None
        return Served(200, path.read_bytes(), 'audio/wav')

    def apple_sample(self, vid):
        found = next((v for v in self.apple_list() if v['id'] == vid), None)
        if not found:
            raise KeyError(vid)
        path = self.samples_dir() / f'apple-{vid}.wav'
        if not path.is_file():
            tmp = path.with_name(f'.{path.name}.part.wav')
            try:
                self.apple_voice(found['name']).synth(SAMPLE_PHRASE, tmp)
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
        return Served(200, path.read_bytes(), 'audio/wav')

    def preview(self, percent):
        """Образец выбранного голоса на заданной скорости (percent — скорость × 100); ElevenLabs — из готового образца, без кредитов."""
        speed = valid_speed(int(percent) / 100)
        chosen = self.chosen_voice()
        folder = self.samples_dir()
        out = folder / f'.preview-{percent}-{uuid.uuid4().hex}.wav'      # у одновременных запросов файлы разные
        try:
            if chosen['engine'] == 'elevenlabs':
                src = folder / f'{chosen.get("voice_id")}.mp3'
                if not src.is_file():
                    raise ValueError('Сначала послушайте голоса ElevenLabs')
                _to_wav(src, out, speed)
            else:
                voice = self.neural_voice()
                voice.speed = speed
                voice.synth(SAMPLE_PHRASE, out)
            return Served(200, out.read_bytes(), 'audio/wav')
        finally:
            out.unlink(missing_ok=True)

    def sample(self, voice_id):
        if isinstance(voice_id, str) and re.fullmatch(r'preview-\d{2,3}', voice_id):
            return self.preview(voice_id[8:])
        if isinstance(voice_id, str) and voice_id.startswith('apple-'):
            return self.apple_sample(voice_id[6:])
        if isinstance(voice_id, str) and voice_id.startswith('silero-') and voice_id[7:] in SILERO_VOICES:
            return self.silero_sample(voice_id[7:])
        if not valid_voice_id(voice_id) or not any(v['id'] == voice_id for v in self.app.store.setting('reels_voice_list', [])):
            raise KeyError(voice_id)
        path = self.samples_dir() / f'{voice_id}.mp3'
        if not path.is_file():
            raise KeyError(voice_id)
        return Served(200, path.read_bytes(), 'audio/mpeg')

    def _fail(self, kind, owner_id, job, text):
        try:
            self.store.set_status(kind, owner_id, 'failed', text)
        except KeyError:
            pass
        self._finish(job, status='failed', error=text)

    def _render(self, kind, owner_id, job, voice, before=None):
        """before — статус до задания (для «Сделать Reels» — до сценария): запланированный ролик остаётся в плане."""
        neural = voice == 'neural'
        job.update(task='reel_render', status='running', message='Собираю ролик')
        self.app.store.job(job['id'], job)
        before = before or (self.store.get(kind, owner_id) or {}).get('status')
        keep = []
        try:
            engine = self.neural_voice() if neural else self.draft_voice()
            engine.speed = self.speed()
            reel = self.store.set_status(kind, owner_id, 'rendering')
            if neural and speech_mod.missing(reel['script']):      # старый сценарий или правка текста: речь дописываем сейчас
                try:
                    models = self.app.reel_models()
                except Exception:
                    models = []
                filled, warns = self._add_speech(reel['script'], models)
                reel = self.store.change(kind, owner_id, None, lambda r: r.update(script=filled, warnings=warns))
            script, revision = reel['script'], reel['revision']
            sh = scenes_hash(script)
            post = self.owner(kind, owner_id)
            folder = self.store.dir(kind, owner_id)
            name = 'final' if neural else 'draft'
            wav_dir = folder / f'voice-{name}'
            durations = voice_scenes(script, engine, wav_dir, folder / 'voice-cache')
            wavs = [wav_dir / f'scene-{i}.wav' for i in range(len(script['scenes']))]
            style = style_for(kind, {'title': post['title'], 'series': post['series'], 'cover': post['cover']})
            look = reel.get('look') or 'static'
            style['look'] = look if look in LOOKS else 'static'
            if neural:    # render заменит файлы только при успехе; старые сохраняем копией на этот случай
                for old, prev in (('final.mp4', 'final.prev.mp4'), ('final-poster.jpg', 'final-poster.prev.jpg')):
                    if (folder / old).is_file():
                        shutil.copy2(folder / old, folder / f'.keep-{prev}')
                        keep.append((folder / f'.keep-{prev}', folder / prev))
            made = self.render(script, wavs, durations, style, folder, name)
            for tmp, prev in keep:
                tmp.replace(prev)
            keep = []
            built = {'script_revision': revision, 'scenes_hash': sh, 'voice': 'neural' if neural else 'draft', 'voice_sig': voice_signature(engine), 'look': style['look'], 'video': made['video'],
                     'poster': made['poster'], 'duration': made['duration'],
                     'durations': list(made.get('durations') or durations), 'at': now()}
            self.store.set_built(kind, owner_id, built)
            same = scenes_hash(self.store.get(kind, owner_id)['script']) == sh    # подпись могла измениться: сцены те же
            if before == 'planned':     # дата остаётся; устаревший сценарий и черновой голос планировщик не отправит
                self.store.set_status(kind, owner_id, 'planned')
            else:
                self.store.set_status(kind, owner_id, ('final' if neural else 'draft') if same else 'script')
            if neural and same and before != 'planned':
                try:    # предложение даты; в план само не ставится
                    suggest = self.suggest_for(kind, owner_id)
                    self.store.change(kind, owner_id, None, lambda r: r.update(suggest_at=suggest))
                except Exception:
                    pass
            self._finish(job, status='done', message='Готово')
        except Exception as e:
            text = str(e) if isinstance(e, ValueError) else 'Ролик не собрался'
            if neural and before:    # прежний ролик остаётся как был, ошибка видна рядом
                try:
                    self.store.set_status(kind, owner_id, before, text)
                except KeyError:
                    pass
                self._finish(job, status='failed', error=text)
            else:
                self._fail(kind, owner_id, job, text)
        finally:
            for tmp, _ in keep:
                tmp.unlink(missing_ok=True)

    # --- публикация ---------------------------------------------------------------------------
    def caption_of(self, kind, owner_id, reel):
        """Подпись к ролику; строка об ИИ — только если пост её несёт."""
        from ..morning import AI_NOTE
        post = self.owner(kind, owner_id)
        text = (reel.get('script') or {}).get('caption') or ''
        return text + ('\n\n' + AI_NOTE['ru'] if post['ai_note'] else ''), post

    def _check_ready(self, reel):
        built = reel.get('built')
        if not built or built.get('voice') != 'neural':
            raise ValueError('Сначала озвучьте ролик чисто')
        if self.is_stale(reel):
            raise ValueError('Сценарий изменён — пересоберите ролик')
        script = reel.get('script') or {}
        if reel.get('check') or script.get('checked') is not True:   # подпись можно править без пересборки, но и она проверена
            raise ValueError(SCRIPT_ERRORS)

    def _targets(self, platforms):
        if not isinstance(platforms, list) or not platforms or not all(isinstance(p, str) for p in platforms) \
                or any(p not in PLATFORMS for p in platforms):
            raise ValueError('Отметьте, куда отправить ролик')
        connected = {a['platform'] for a in self.app.pick_targets()}
        missing = [p for p in platforms if p not in connected]
        if missing:
            raise ValueError('Площадка не подключена: ' + ', '.join(missing))
        return list(dict.fromkeys(platforms))

    def default_platforms(self):
        """По умолчанию — подключённые Instagram и Facebook (Telegram только по галочке)."""
        connected = {a['platform'] for a in self.app.pick_targets()}
        return [p for p in ('instagram', 'facebook') if p in connected]

    def start_deliver(self, kind, owner_id, platforms, remember=True):
        self.owner(kind, owner_id)
        reel = self.store.get(kind, owner_id)
        if reel is None:
            raise KeyError(owner_id)
        self._check_ready(reel)
        platforms = self._targets(platforms)
        job = self._job(owner_id, 'reel_deliver', 'Публикую ролик')
        with self._reserved(job):
            self._recheck(kind, owner_id, job)
            if remember:
                self.store.change(kind, owner_id, None, lambda r: r.update(platforms=platforms))
        self._submit(job, self._deliver, kind, owner_id, job, platforms)
        return job

    def _recheck(self, kind, owner_id, job):
        """Правка могла успеть между проверкой и занятием задания: проверяем ещё раз, уже под защитой задания."""
        try:
            self._check_ready(self.store.get(kind, owner_id))
        except ValueError as e:
            self._finish(job, status='failed', error=str(e))
            raise

    def retry(self, kind, owner_id, platform):
        reel = self.store.get(kind, owner_id)
        if reel is None:
            raise KeyError(owner_id)
        done = (reel.get('deliveries') or {}).get(platform) or {}
        comment_only = done.get('status') == 'published' and (done.get('comment') or {}).get('status') == 'failed'
        if done.get('status') != 'failed' and not comment_only:
            raise ValueError('Повторять нечего')
        if not comment_only:
            self._check_ready(reel)
        self.owner(kind, owner_id)
        self._targets([platform])
        job = self._job(owner_id, 'reel_deliver', 'Повторяю отправку ролика')
        with self._reserved(job):
            if not comment_only:
                self._recheck(kind, owner_id, job)
        self._submit(job, self._deliver, kind, owner_id, job, [platform])
        return job

    def _translate_kk(self, text):
        from ..morning import MorningPicks
        consent = self.app.schedule_consent()
        provider, reviewer = self.app.model_pair('prepare', bool(consent), consent)
        service = MorningPicks(self.app.store, provider, reviewer, None)
        kk = service.translate({'title': '', 'body': text})['kk_body']
        if not kk and service.errors:      # причина сбоя модели вместо безликого «не ответила»
            log.warning('kk caption: %s', service.errors[-1])
            last = str(service.errors[-1]).split(' <- ')[0].split(': ', 1)[-1]
            raise ValueError('Перевод не получился: ' + last[:160])
        return kk

    def _kk_caption(self, kind, owner_id, ru):
        """(текст, ошибка). Переводится один раз; перевод держится, пока подпись та же."""
        from .check import numbers
        reel = self.store.get(kind, owner_id)
        if reel.get('kk_caption') and reel.get('kk_for') == ru:
            return reel['kk_caption'], None
        try:
            kk = (self.translate(ru) or '').strip()
        except Exception as e:
            return None, str(e) if isinstance(e, ValueError) else 'Перевод не получился'
        if not kk:
            return None, 'Перевод не получился: модель не ответила'
        if sorted(numbers(kk)) != sorted(numbers(ru)):    # порядок слов в казахском другой: сравниваем набор чисел
            return None, NUMBERS_BROKEN
        self.store.change(kind, owner_id, None, lambda r: r.update(kk_caption=kk, kk_for=ru))
        return kk, None

    @staticmethod
    def _chunks(text, limit):
        parts, cur = [], ''
        for para in text.split('\n\n'):
            while len(para) > limit:
                cut = para.rfind(' ', 0, limit)
                cut = cut if cut > 0 else limit
                if cur:
                    parts.append(cur)
                    cur = ''
                parts.append(para[:cut].rstrip())
                para = para[cut:].lstrip()
            if cur and len(cur) + 2 + len(para) <= limit:
                cur += '\n\n' + para
            else:
                if cur:
                    parts.append(cur)
                cur = para
        return parts + ([cur] if cur else [])

    def _kk_reel_comment(self, client, account, platform, post_id, kk, ai_note, sent=None):
        """Казахская подпись первым комментарием; sent — части, ушедшие раньше."""
        from ..compose import COMMENT_LIMITS
        from ..delivery import DeliveryUnknown
        from ..morning import AI_NOTE
        limit = COMMENT_LIMITS.get(platform, 2200)
        text = '🇰🇿 ' + kk.strip()
        if ai_note and len(text) + 2 + len(AI_NOTE['kk']) <= limit:
            text += '\n\n' + AI_NOTE['kk']
        ids = list(sent or [])
        try:
            for part in self._chunks(text, limit)[len(ids):]:
                ids.append(client.add_comment(account['id'], platform, post_id, part))
            return {'status': 'published', 'ids': ids}
        except DeliveryUnknown as e:
            return {'status': 'unknown', 'error': str(e), 'ids': ids}
        except Exception as e:
            return {'status': 'failed', 'error': str(e) if isinstance(e, ValueError) else 'Площадка не ответила', 'ids': ids}

    def _deliver(self, kind, owner_id, job, platforms):
        reelname = {'instagram': 'Instagram', 'facebook': 'Facebook', 'telegram': 'Telegram'}
        from ..delivery import DeliveryRejected, DeliveryUnknown
        job.update(status='running')
        self.app.store.job(job['id'], job)
        record = lambda platform, entry: self.store.set_delivery(kind, owner_id, platform, entry)
        try:
            client = self.app.accounts.client()
            memo = {}
            lost = []

            def kk_for(ru):
                if ru not in memo:
                    memo[ru] = self._kk_caption(kind, owner_id, ru)
                return memo[ru]
            for account in self.app.pick_targets():
                platform = account['platform']
                if platform not in platforms:
                    continue
                reel = self.store.get(kind, owner_id)
                done = (reel.get('deliveries') or {}).get(platform) or {}
                full, post = self.caption_of(kind, owner_id, reel)
                ru = (reel.get('script') or {}).get('caption') or ''
                if done.get('status') == 'published' and done.get('caption') is not None:
                    ru = done['caption']   # комментарий — к той подписи, с которой ролик вышел
                ai_note = bool(post['ai_note'])

                def comment(post_id, sent=None):
                    if platform not in COMMENT_PLATFORMS:
                        return None
                    try:
                        kk, error = kk_for(ru)
                        if not kk:
                            return {'status': 'failed', 'error': error, 'ids': list(sent or [])}
                        return self._kk_reel_comment(client, account, platform, post_id, kk, ai_note, sent)
                    except Exception:
                        return {'status': 'failed', 'error': 'Комментарий не отправлен', 'ids': list(sent or [])}
                if done.get('status') == 'published' and (done.get('comment') or {}).get('status') == 'failed' and done.get('post_id'):
                    record(platform, {**done, 'comment': comment(done['post_id'], done['comment'].get('ids'))})
                    continue
                if done.get('status') in ('published', 'unknown'):
                    continue   # дважды не публикуем
                video = self.store.dir(kind, owner_id) / reel['built']['video']
                try:   # метка до отправки: если дальше что-то собьётся, ролик не уйдёт второй раз
                    record(platform, {'status': 'unknown', 'note': 'отправляется', 'at': now()})
                except Exception:
                    self._finish(job, status='failed', error='Не удалось записать отправку, ролик не отправлялся')
                    return
                try:
                    result = client.create_reel(account['id'], platform, video, full, True)
                    for _ in range(IG_POLLS):    # окно клиента — десять минут
                        if not (isinstance(result, dict) and result.get('pending')):
                            break
                        self.sleep(IG_POLL_GAP)
                        result = client.create_reel(account['id'], platform, video, full, True, pending=result)
                    if isinstance(result, dict) and result.get('pending'):
                        # media_publish не вызывался: ролика на площадке нет, повтор безопасен
                        record(platform, {'status': 'failed', 'error': IG_NOT_PROCESSED})
                        continue
                    post_id = result.get('post_id') if isinstance(result, dict) else None
                    entry = {'status': 'published' if post_id else 'unknown', 'post_id': post_id,
                             'account': account.get('remote_name') or account['name'], 'caption': ru, 'at': now()}
                except DeliveryUnknown as e:
                    record(platform, {'status': 'unknown', 'error': str(e)})
                    continue
                except DeliveryRejected as e:
                    record(platform, {'status': 'failed', 'error': str(e)})
                    continue
                except ValueError as e:   # клиент отказал до отправки, но метка уже стоит: остаётся «unknown» с причиной
                    record(platform, {'status': 'unknown', 'error': str(e) or 'Не удалось подтвердить отправку'})
                    continue
                except Exception:   # после метки неизвестная ошибка — не доказательство, что ролик не вышел
                    record(platform, {'status': 'unknown', 'error': 'Не удалось подтвердить отправку'})
                    continue
                # Ролик уже у площадки: что бы дальше ни случилось, запись не станет «failed» (иначе повтор опубликует второй раз)
                if post_id and platform in COMMENT_PLATFORMS:
                    try:
                        record(platform, {**entry, 'comment': {'status': 'sending'}})
                    except Exception:
                        pass
                    try:
                        entry['comment'] = comment(post_id)
                    except Exception:
                        entry['comment'] = {'status': 'failed', 'error': 'Комментарий не отправлен'}
                for _ in range(3):
                    try:
                        record(platform, entry)
                        break
                    except Exception:
                        continue
                else:
                    lost.append(platform)   # метка «unknown» остаётся: повторно не уйдёт
            try:
                fresh = self.store.get(kind, owner_id)
                if any(d.get('status') == 'published' for d in (fresh.get('deliveries') or {}).values()) and fresh['status'] != 'published':
                    self.store.set_status(kind, owner_id, 'published')
            except Exception:
                pass      # итог по площадкам важнее статуса: ниже он всё равно будет назван
            if lost:
                self._finish(job, status='failed', error='Ролик опубликован, итог не сохранён: ' + ', '.join(reelname.get(p, p) for p in lost))
                return
            self._finish(job, status='done', message='Готово')
        except Exception as e:
            self._finish(job, status='failed', error=str(e) if isinstance(e, ValueError) else 'Публикация прервана')

    def resolve(self, kind, owner_id, platform, outcome, url=None):
        """Автор сверил площадку вручную и подтверждает итог неясной отправки ('unknown'): вышел или не вышел.
        Сама отправка заново не уходит; при «не вышел» запись становится 'failed' и доступен обычный повтор."""
        self.owner(kind, owner_id)
        if platform not in PLATFORMS:
            raise ValueError('Неизвестная площадка')
        if outcome not in ('published', 'failed'):
            raise ValueError('Укажите, вышел ролик или нет')
        if url is not None and (not isinstance(url, str) or len(url) > 500
                                or (url.strip() and not re.fullmatch(r'https?://\S+', url.strip()))):
            raise ValueError('Ссылка на ролик должна начинаться с http:// или https://')
        url = (url or '').strip() or None
        if self.store.get(kind, owner_id) is None:
            raise KeyError(owner_id)
        if self.app.store.active_job('reel:' + owner_id):
            raise Conflict('Дождитесь окончания работы над роликом')

        def mutate(r):
            if self.app.store.active_job('reel:' + owner_id):
                raise Conflict('Дождитесь окончания работы над роликом')
            old = (r.get('deliveries') or {}).get(platform) or {}
            if old.get('status') != 'unknown':
                raise ValueError('Итог этой отправки уже известен')
            if outcome == 'published':
                entry = {'status': 'published', 'post_id': None, 'url': url, 'resolved': 'author',
                         'caption': (r.get('script') or {}).get('caption') or '', 'at': now()}
            else:
                entry = {'status': 'failed', 'error': 'Автор проверил: ролика на площадке нет', 'resolved': 'author'}
            r['deliveries'][platform] = entry
            if outcome == 'published':
                r['status'] = 'published'
        self.store.change(kind, owner_id, None, mutate)
        return self.view(kind, owner_id)

    # --- план ---------------------------------------------------------------------------------
    def suggest_for(self, kind, owner_id, now=None):
        """Предложенный слот: за 1-3 дня до запланированного поста подборки, иначе завтра."""
        from datetime import date
        from ..plan import local_now
        post = self.owner(kind, owner_id)
        day = None
        if kind == 'pick' and post.get('plan_at') and not post.get('published_at'):
            day = date.fromisoformat(post['plan_at'][:10])
        return self.app.plan.suggest_reel_slot(day, now or local_now())

    def _fresh_suggestion(self, kind, owner_id, reel):
        """Предложенная дата для готового ролика: если её нет или она прошла — новая. Возвращает запись."""
        from ..plan import local_now, parse_at
        try:
            at = reel.get('suggest_at')
            if at and parse_at(at) > local_now():
                return reel
            suggest = self.suggest_for(kind, owner_id)
            return self.store.change(kind, owner_id, None, lambda r: r.update(suggest_at=suggest))
        except Exception:
            return reel

    def plan(self, kind, owner_id, at, confirm_same_day=False, platforms=None):
        """Поставить ролик на дату или снять с плана (at=None). Совпадение дня с постом — только с подтверждением.
        platforms — галочки площадок; без них подключённые Instagram и Facebook."""
        from ..plan import LATE, local_now, parse_at
        self.owner(kind, owner_id)
        reel = self.store.get(kind, owner_id)
        if reel is None:
            raise KeyError(owner_id)
        if self.app.store.active_job('reel:' + owner_id):
            raise Conflict('Дождитесь окончания работы над роликом')
        if reel['status'] == 'published':
            raise ValueError('Ролик уже опубликован')
        if at is None:
            built = reel.get('built')
            back = 'script' if not built or self.is_stale(reel) else ('final' if built.get('voice') == 'neural' else 'draft')

            def clear(r):
                for k in ('plan_at', 'same_day_confirmed', 'dispatched_at', 'suggest_at'):
                    r[k] = None
                r['status'] = back if r['status'] in ('planned', 'waiting_date') else r['status']
                r['error'] = None
            reel = self.store.change(kind, owner_id, None, clear)
            self._fresh_suggestion(kind, owner_id, reel)     # после снятия своё окно уже свободно
            return self.view(kind, owner_id)
        when = parse_at(at)
        if when < local_now() - timedelta(minutes=1):
            raise ValueError('Это время уже прошло. Выберите будущий час')
        self._check_ready(reel)
        if platforms is None:
            platforms = self.default_platforms()
            if not platforms:
                raise ValueError(NO_PLATFORMS)
        platforms = self._targets(platforms)
        conflict = self.app.plan.reel_conflict(kind, owner_id, at, platforms)
        if conflict and not confirm_same_day:
            return {'conflict': True, 'suggest': self.suggest_for(kind, owner_id)}

        def put(r):
            r.update(plan_at=at, status='planned', error=None, suggest_at=None, dispatched_at=None,
                     same_day_confirmed=at[:10] if conflict else None, platforms=platforms)
        self.store.change(kind, owner_id, None, put)
        return self.view(kind, owner_id)

    # --- оформление ---------------------------------------------------------------------------
    def default_look(self):
        """Оформление новых роликов: последнее выбранное автором (reels_look); пока не выбрано — статичное."""
        value = self.app.store.setting('reels_look')
        return value if value in LOOKS else 'static'

    def set_look(self, kind, owner_id, look):
        self.owner(kind, owner_id)
        if look not in LOOKS:
            raise ValueError('Неизвестное оформление: ' + ' / '.join(LOOK_NAMES.values()))
        if self.app.store.active_job('reel:' + owner_id):
            raise Conflict('Дождитесь окончания работы над роликом')
        current = self.store.get(kind, owner_id)
        if current is None:
            raise KeyError(owner_id)
        if current['status'] == 'published':
            raise ValueError(PUBLISHED)

        def mutate(reel):
            if self.app.store.active_job('reel:' + owner_id):
                raise Conflict('Дождитесь окончания работы над роликом')
            if reel['status'] == 'published':
                raise ValueError(PUBLISHED)
            reel['look'] = look
        self.store.change(kind, owner_id, None, mutate)
        self.app.store.set_setting('reels_look', look)
        return self.view(kind, owner_id)

    # --- правка автора ------------------------------------------------------------------------
    def edit(self, kind, owner_id, revision, script):
        self.owner(kind, owner_id)
        if not isinstance(revision, int) or isinstance(revision, bool):
            raise ValueError('Обновите страницу: нет версии ролика')
        if self.app.store.active_job('reel:' + owner_id):
            raise Conflict('Дождитесь окончания работы над роликом')
        current = self.store.get(kind, owner_id)
        if current is None:
            raise KeyError(owner_id)
        if current['status'] == 'published':
            raise ValueError('Ролик уже опубликован')
        keep = current['status'] == 'planned'
        if not isinstance(script, dict) or not isinstance(script.get('scenes'), list) \
                or not all(isinstance(s, dict) for s in script['scenes']):
            raise ValueError('Сценарий должен быть списком сцен')
        post = self.owner(kind, owner_id)
        problems = self._problems(script, post)
        script = {**script, 'checked': not problems}
        spoken = {s.get('voice'): s['speech'] for s in current.get('script', {}).get('scenes', [])
                  if isinstance(s, dict) and isinstance(s.get('speech'), str) and s['speech'].strip()}
        script['scenes'] = [{**{k: v for k, v in s.items() if k != 'speech'},
                             **({'speech': spoken[s.get('voice')]} if s.get('voice') in spoken else {})} for s in script['scenes']]

        def mutate(reel):
            if self.app.store.active_job('reel:' + owner_id):     # задание могло занять ролик с проверки выше
                raise Conflict('Дождитесь окончания работы над роликом')
            if reel['status'] == 'published':
                raise ValueError('Ролик уже опубликован')
            reel['script'] = script
            reel['check'] = problems
            if not keep:
                reel['status'] = 'script'
            reel['error'] = None
        return self.view_of(self.store.change(kind, owner_id, revision, mutate))

    @staticmethod
    def _problems(script, post):
        """Ошибки формы и проверки цифр в формате check: [{'scene': i | -1, 'error': текст}]."""
        problems = [{'scene': -1, 'error': e} for e in script_mod._shape_errors(script)]
        return problems + check_script(script, post['body'], post['kk_body'])

    def view_of(self, reel):
        return self.view(reel['kind'], reel['owner_id'])

    # --- файлы --------------------------------------------------------------------------------
    def file(self, kind, owner_id, what, range_header=None):
        reel = self.store.get(kind, owner_id)
        built = (reel or {}).get('built')
        if not built or what not in TYPES:
            raise KeyError(owner_id)
        folder = self.store.dir(kind, owner_id).resolve()
        path = (folder / built[what]).resolve()
        if path.parent != folder or not path.is_file():
            raise KeyError(owner_id)
        size = path.stat().st_size
        if range_header:
            span = _range(range_header, size)
            if not span:
                return Served(416, b'', TYPES[what], {'Content-Range': f'bytes */{size}'})
            start, end = span
            with path.open('rb') as f:
                f.seek(start)
                body = f.read(end - start + 1)
            return Served(206, body, TYPES[what], {'Content-Range': f'bytes {start}-{end}/{size}',
                                                   'Accept-Ranges': 'bytes'})
        return Served(200, path.read_bytes(), TYPES[what], {'Accept-Ranges': 'bytes'})

    # --- маршруты -----------------------------------------------------------------------------
    def voice_route(self, method, rest, data):
        if method == 'GET' and rest == []:
            return 200, self.voice_state()
        if method == 'GET' and len(rest) == 2 and rest[0] == 'sample':
            served = self.sample(rest[1])
            return served.status, served
        if method == 'POST' and rest == ['key']:
            return 200, self.save_key(data.get('key'))
        if method == 'POST' and rest == ['speed']:
            return 200, self.set_speed(data.get('speed'))
        if method == 'POST' and rest == ['samples']:
            return 202, self.start_samples()
        if method == 'POST' and rest == ['choose']:
            return 200, self.choose_voice(data.get('voice_id'), data.get('engine'))
        return None

    def route(self, method, parts, data):
        """parts = ['api','reels',kind,id[,action]]; None, если маршрут не ролика."""
        if parts[:3] == ['api', 'reels', 'voice']:
            return self.voice_route(method, parts[3:], data)
        if parts[:2] != ['api', 'reels'] or len(parts) not in (4, 5):
            return None
        kind, owner_id = parts[2], parts[3]
        action = parts[4] if len(parts) == 5 else None
        if method == 'GET' and action is None:
            self.owner(kind, owner_id)      # нет поста или он в архиве — 404
            return 200, self.view(kind, owner_id)
        if method == 'GET' and action in TYPES:
            served = self.file(kind, owner_id, action, data.get('range'))
            return served.status, served
        if method == 'POST' and action == 'make':
            return 202, self.start_make(kind, owner_id)
        if method == 'POST' and action == 'render':
            return 202, self.start_render(kind, owner_id, data.get('voice', 'draft'))
        if method == 'POST' and action == 'deliver':
            return 202, self.start_deliver(kind, owner_id, data.get('platforms'))
        if method == 'POST' and action == 'retry':
            return 202, self.retry(kind, owner_id, data.get('platform'))
        if method == 'POST' and action == 'plan':
            return 200, self.plan(kind, owner_id, data.get('at'), bool(data.get('confirm')), data.get('platforms'))
        if method == 'POST' and action == 'resolve':
            return 200, self.resolve(kind, owner_id, data.get('platform'), data.get('outcome'), data.get('url'))
        if method == 'POST' and action == 'look':
            return 200, self.set_look(kind, owner_id, data.get('look'))
        if method == 'POST' and action == 'script':
            return 200, self.edit(kind, owner_id, data.get('revision'), data.get('script'))
        return None

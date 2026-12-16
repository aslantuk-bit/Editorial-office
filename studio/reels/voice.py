"""Голос для Reels: протокол synth(text, out) -> секунды и черновой голос macOS."""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path

from ..tls import tls_context

PAUSE = 0.25      # тишина после речи сцены (после последней не добавляется)
LEAD = 0.15       # вдох перед хуком
SAY = '/usr/bin/say'
FFMPEG = '/opt/homebrew/bin/ffmpeg'
FFPROBE = '/opt/homebrew/bin/ffprobe'
TIMEOUT = 60
FAIL = 'Черновой голос не получился'


def _run(args):
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        raise ValueError(FAIL) from None


def duration(path: Path) -> float:
    done = _run([FFPROBE, '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', str(path)])
    try:
        return float(done.stdout.decode().strip())
    except ValueError:
        raise ValueError(FAIL) from None


def _temp(out: Path, suffix: str) -> Path:
    try:
        fd, name = tempfile.mkstemp(suffix=suffix, dir=out.parent)
    except OSError:
        raise ValueError(FAIL) from None
    os.close(fd)
    return Path(name)


SPEED_MIN, SPEED_MAX = 0.75, 1.5
DEFAULT_SPEED = 1.15      # темп Reels; сохранённое автором значение важнее
SPEED_ERROR = 'Скорость речи — от 0,75× до 1,5×'


def valid_speed(value):
    """Скорость речи: число 0,75–1,5 с шагом 0,05; иначе ValueError. Возвращает float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(SPEED_ERROR)
    if not SPEED_MIN - 1e-9 <= value <= SPEED_MAX + 1e-9 or abs(value * 20 - round(value * 20)) > 1e-6:
        raise ValueError(SPEED_ERROR)
    return round(float(value), 2)


def speed_tag(speed) -> str:
    """Хвост ключа кэша; при обычной скорости пустой, чтобы прежний кэш (и оплаченная озвучка) не терялся."""
    return '' if abs((speed or 1.0) - 1.0) < 1e-9 else f':s{speed:.2f}'


_SOXR = []


def resample_filter() -> str:
    """Качественная передискретизация до 44,1 кГц: soxr, если он есть в этом ffmpeg, иначе swr с длинным фильтром."""
    if not _SOXR:
        try:
            subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=24000:d=0.1', '-af',
                            'aresample=44100:resampler=soxr', '-f', 'null', '-'], check=True, capture_output=True, timeout=20)
            _SOXR.append('aresample=44100:resampler=soxr:precision=28')
        except (OSError, subprocess.SubprocessError):
            _SOXR.append('aresample=44100:filter_size=64:cutoff=0.97')
    return _SOXR[0]


def _to_wav(src: Path, out: Path, speed: float = 1.0):
    """Общая обработка: 44,1 кГц моно s16le; скорость — atempo (высота голоса сохраняется)."""
    filters = ([f'atempo={speed:.2f}'] if abs((speed or 1.0) - 1.0) >= 1e-9 else []) + [resample_filter()]
    _run([FFMPEG, '-y', '-v', 'error', '-i', str(src), '-af', ','.join(filters), '-ar', '44100', '-ac', '1', '-c:a', 'pcm_s16le', str(out)])


DRAFT_VOICES = ('Yuri (Enhanced)', 'Yuri', 'Milena')     # мужской голос, как у чистовой озвучки; Milena — встроенный запасной


def draft_voice_name(listing=None) -> str:
    """Первый установленный голос из DRAFT_VOICES. listing — вывод `say -v ?` (для тестов)."""
    if listing is None:
        try:
            listing = subprocess.run([SAY, '-v', '?'], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            listing = ''
    names = {re.split(r'\s{2,}', line.strip())[0] for line in listing.splitlines() if line.strip()}
    return next((n for n in DRAFT_VOICES if n in names), 'Milena')


class DraftVoice:
    """say -v <Yuri (Enhanced) | Yuri | Milena> -r 185 -> AIFF -> ffmpeg -> WAV 44,1 кГц моно."""
    speed = 1.0

    def __init__(self, name=None):
        self.name = name or draft_voice_name()

    @property
    def cache_key(self):
        return f'say:{self.name}:185:44100' + speed_tag(self.speed)

    def synth(self, text: str, out: Path) -> float:
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Нет текста для озвучки')
        out = Path(out)
        tmp = _temp(out, '.aiff')
        try:
            _run([SAY, '-v', self.name, '-r', '185', '-o', str(tmp), '--', text])
            _to_wav(tmp, out, self.speed)
            return duration(out)
        except ValueError:
            out.unlink(missing_ok=True)      # недописанный WAV не оставляем
            raise
        finally:
            tmp.unlink(missing_ok=True)


HOST = 'api.elevenlabs.io'
MODEL = 'eleven_multilingual_v2'
SAMPLE_COUNT = 4
_VOICE_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
_RUSSIAN = ('ru', 'rus', 'russian', 'русский')


def valid_voice_id(voice_id) -> bool:
    return isinstance(voice_id, str) and bool(_VOICE_ID.fullmatch(voice_id))


def https_transport(method, path, headers, body):
    """Один запрос к площадке: (код, тело). Ошибки сети — без подробностей, ключ в текст не попадает."""
    conn = http.client.HTTPSConnection(HOST, context=tls_context(), timeout=60)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    except (OSError, http.client.HTTPException):
        raise ValueError('Голос не получился') from None
    finally:
        conn.close()


def _says_russian(voice) -> bool:
    labels = voice.get('labels') if isinstance(voice.get('labels'), dict) else {}
    seen = [str(v).strip().lower() for k, v in labels.items() if k in ('language', 'accent', 'locale')]
    for item in voice.get('verified_languages') or []:
        if isinstance(item, dict):
            seen += [str(item.get(k) or '').strip().lower() for k in ('language', 'locale', 'accent')]
    return any(v in _RUSSIAN or v.startswith('ru-') or 'russian' in v for v in seen)


def _multilingual(voice) -> bool:
    labels = voice.get('labels') if isinstance(voice.get('labels'), dict) else {}
    if 'multilingual' in ' '.join(str(v).lower() for v in labels.values()):
        return True
    if len(voice.get('verified_languages') or []) > 1:
        return True
    return MODEL in (voice.get('high_quality_base_model_ids') or [])


def choose_voices(raw: list) -> list[dict]:
    """Правило подбора: сначала голоса, у которых в метках или проверенных языках русский,
    затем многоязычные (читают и по-русски); внутри группы порядок площадки."""
    russian, multi = [], []
    for v in raw:
        if not isinstance(v, dict) or not valid_voice_id(v.get('voice_id')):
            continue
        item = {'id': v['voice_id'], 'name': str(v.get('name') or v['voice_id'])[:80]}
        if _says_russian(v):
            russian.append(item)
        elif _multilingual(v):
            multi.append(item)
    return russian + multi


class ElevenLabsVoice:
    """Чистовой голос: ElevenLabs -> MP3 -> ffmpeg -> WAV 44,1 кГц моно. transport(method, path, headers, body)."""

    def __init__(self, key: str, voice_id: str, transport=None):
        if not isinstance(key, str) or not key.strip():
            raise ValueError('Подключите голос в «Настройках»')
        self._key = key.strip()
        self.voice_id = voice_id
        self.transport = transport or https_transport
        self.speed = 1.0
        self.post_speed = True    # озвучка в кэше хранится без ускорения (кредиты не тратятся при смене скорости)

    # Казахстанское произношение для диктора: мягкое «теньгье» вместо российского «тэнгэ» (выбрано автором на слух).
    # Только во входе ElevenLabs; на экране и в подписях остаётся «тенге».
    PRONOUNCE = ((re.compile(r'(?<![А-Яа-яЁё])тенге(?![А-Яа-яЁё])', re.IGNORECASE), 'теньгье'),)

    def pronounce(self, text: str) -> str:
        for pattern, spoken in self.PRONOUNCE:
            text = pattern.sub(lambda m: spoken.capitalize() if m.group(0)[0].isupper() else spoken, text)
        return text

    @property
    def cache_key(self):
        """Голос и модель, но не ключ: тот же голос с новым ключом звучит так же."""
        return f'elevenlabs:{MODEL}:{self.voice_id}'

    def _call(self, method, path, body=None):
        headers = {'xi-api-key': self._key, 'Accept': 'application/json' if method == 'GET' else 'audio/mpeg'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        try:
            status, data = self.transport(method, path, headers, body)
        except ValueError:
            raise
        except Exception:
            raise ValueError('Голос не получился') from None
        if not isinstance(status, int) or not 200 <= status < 300:
            raise ValueError(f'Голос не получился (HTTP {status})')
        return data

    def voices(self) -> list[dict]:
        data = self._call('GET', '/v1/voices')
        try:
            raw = json.loads(data.decode('utf-8')).get('voices') or []
        except (ValueError, AttributeError):
            raise ValueError('Голос не получился') from None
        return choose_voices(raw)

    def speak(self, text: str) -> bytes:
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Нет текста для озвучки')
        if not valid_voice_id(self.voice_id):
            raise ValueError('Подключите голос в «Настройках»')
        body = json.dumps({'text': text, 'model_id': MODEL}, ensure_ascii=False).encode('utf-8')
        data = self._call('POST', f'/v1/text-to-speech/{self.voice_id}?output_format=mp3_44100_128', body)
        if not data:
            raise ValueError('Голос не получился')
        return data

    def synth(self, text: str, out: Path) -> float:
        audio = self.speak(text)
        out = Path(out)
        tmp = _temp(out, '.mp3')
        try:
            try:
                tmp.write_bytes(audio)
            except OSError:
                raise ValueError('Голос не получился') from None
            _to_wav(tmp, out)      # скорость накладывает voice_scenes поверх кэшированного звука
            return duration(out)
        except ValueError:
            out.unlink(missing_ok=True)
            raise
        finally:
            tmp.unlink(missing_ok=True)


SILERO_URL = 'http://127.0.0.1:18795'
SILERO_VOICES = ('aidar', 'baya', 'eugene', 'kseniya', 'xenia')
SILERO_DEFAULT = 'aidar'
SILERO_MAX = 4000
SILERO_OLD = 'Служба голоса устарела — перезапустите её'
SILERO_FAIL = 'Голос Silero не ответил — проверьте, что служба голоса запущена'


def silero_transport(url):
    """Настоящий запрос к локальной службе: transport(method, path, body, timeout) -> (код, тело)."""
    def call(method, path, body=None, timeout=TIMEOUT):
        parts = urllib.parse.urlsplit(url)
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers={'Content-Type': 'text/plain; charset=utf-8'} if body else {})
            resp = conn.getresponse()
            return resp.status, resp.read()
        except (OSError, http.client.HTTPException):
            raise ValueError(SILERO_FAIL) from None
        finally:
            conn.close()
    return call


def silero_health(transport=None, url=SILERO_URL) -> dict:
    """{'ok': bool, 'voices': [...]}: проверка службы за 2 секунды; любой сбой — ok False."""
    try:
        status, data = (transport or silero_transport(url))('GET', '/health', None, 2)
        info = json.loads(data.decode('utf-8'))
        if status == 200 and isinstance(info, dict) and info.get('ok'):
            found = [v for v in info.get('voices') or [] if v in SILERO_VOICES]
            return {'ok': True, 'voices': found or list(SILERO_VOICES)}
    except Exception:
        pass
    return {'ok': False, 'voices': list(SILERO_VOICES)}


def split_text(text: str, limit: int) -> list[str]:
    """Режет длинный текст по границам предложений (при необходимости слов) на куски не длиннее limit; ничего не теряется."""
    out, cur = [], ''
    for sent in re.split(r'(?<=[.!?…])\s+', text):
        while len(sent) > limit:
            cut = sent.rfind(' ', 0, limit)
            cut = cut if cut > 0 else limit
            if cur:
                out.append(cur)
                cur = ''
            out.append(sent[:cut].strip())
            sent = sent[cut:].strip()
        if cur and len(cur) + len(sent) + 1 > limit:
            out.append(cur)
            cur = sent
        else:
            cur = f'{cur} {sent}'.strip()
    if cur:
        out.append(cur)
    return [p for p in out if p]


def join_wavs(chunks: list[bytes]) -> bytes:
    """Склеивает WAV с одинаковыми параметрами в один."""
    import io
    import wave
    frames, params = [], None
    for blob in chunks:
        try:
            with wave.open(io.BytesIO(blob)) as w:
                if params is None:
                    params = w.getparams()
                frames.append(w.readframes(w.getnframes()))
        except (wave.Error, EOFError):
            raise ValueError(SILERO_FAIL) from None
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setparams(params)
        w.writeframes(b''.join(frames))
    return buf.getvalue()


class SileroVoice:
    """Бесплатный чистовой голос: Silero на этом Mac -> WAV 24 кГц -> ffmpeg -> WAV 44,1 кГц моно."""

    def __init__(self, voice: str = SILERO_DEFAULT, url: str = SILERO_URL, transport=None):
        if voice not in SILERO_VOICES:
            raise ValueError('Неизвестный голос Silero')
        self.voice = voice
        self.transport = transport or silero_transport(url)
        self.speed = 1.0

    @property
    def cache_key(self):
        return f'silero:v5:{self.voice}' + speed_tag(self.speed)

    def _one(self, text: str) -> bytes:
        try:
            status, data = self.transport('POST', f'/tts?voice={self.voice}', text.encode('utf-8'), TIMEOUT)
        except Exception:
            raise ValueError(SILERO_FAIL) from None
        if status == 404:      # служба отвечает, но не знает ?voice= : запущена старая версия
            raise ValueError(SILERO_OLD)
        if not isinstance(status, int) or not 200 <= status < 300 or not data:
            raise ValueError(SILERO_FAIL)
        return data

    def speak(self, text: str) -> bytes:
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Нет текста для озвучки')
        parts = split_text(text.strip(), SILERO_MAX)
        if len(parts) == 1:
            return self._one(parts[0])
        return join_wavs([self._one(p) for p in parts])

    def synth(self, text: str, out: Path) -> float:
        audio = self.speak(text)
        out = Path(out)
        tmp = _temp(out, '.wav')
        try:
            try:
                tmp.write_bytes(audio)
            except OSError:
                raise ValueError(SILERO_FAIL) from None
            _to_wav(tmp, out, self.speed)
            return duration(out)
        except ValueError:
            out.unlink(missing_ok=True)
            raise
        finally:
            tmp.unlink(missing_ok=True)


APPLE_COMPACT = 'Milena'      # компактный голос: только для чернового ролика
_SAY_LINE = re.compile(r'^(?P<name>.+?)\s{2,}(?P<loc>[a-z]{2}_[A-Z]{2})\s+#', re.M)


def apple_id(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_').lower()[:60] or 'voice'


def apple_voices(raw: str = None) -> list[dict]:
    """Русские голоса macOS из `say -v '?'` (кроме компактной Milena): [{'id','name'}]. Нет say — пусто."""
    if raw is None:
        try:
            raw = subprocess.run([SAY, '-v', '?'], check=True, capture_output=True, timeout=10).stdout.decode('utf-8', 'replace')
        except (OSError, subprocess.SubprocessError):
            return []
    found = []
    for m in _SAY_LINE.finditer(raw):
        name = m.group('name').strip()
        if m.group('loc') == 'ru_RU' and name != APPLE_COMPACT:
            found.append({'id': apple_id(name), 'name': name})
    return found


class AppleVoice:
    """Бесплатный чистовой голос macOS (Yuri, Milena Enhanced…): say -v <имя> -o aiff -> ffmpeg -> WAV 44,1 кГц моно."""

    def __init__(self, name: str):
        if not isinstance(name, str) or not name.strip() or name.strip() == APPLE_COMPACT or name.startswith('-'):
            raise ValueError('Этот голос нельзя использовать для чистовой озвучки')
        self.name = name.strip()
        self.speed = 1.0

    @property
    def cache_key(self):
        return f'apple:{self.name}' + speed_tag(self.speed)

    def synth(self, text: str, out: Path) -> float:
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Нет текста для озвучки')
        out = Path(out)
        tmp = _temp(out, '.aiff')
        try:
            _run([SAY, '-v', self.name, '-o', str(tmp), '--', text])
            _to_wav(tmp, out, self.speed)
            return duration(out)
        except ValueError:
            out.unlink(missing_ok=True)
            raise
        finally:
            tmp.unlink(missing_ok=True)


def voice_signature(voice) -> str:
    """Голос, движок и скорость сборки: по ней видно, что ролик озвучен не так, как сейчас настроено."""
    return f'{_engine(voice).split(chr(10))[0]}|s{(getattr(voice, "speed", 1.0) or 1.0):.2f}'


_ABBR = (
    (re.compile(r'(?<!\w)(тыс)\.?(?!\w)', re.I), 'тысяч'),
    (re.compile(r'(?<!\w)(млн)\.?(?!\w)', re.I), 'миллионов'),
    (re.compile(r'(?<!\w)(млрд)\.?(?!\w)', re.I), 'миллиардов'),
    (re.compile(r'(?<!\w)(трлн)\.?(?!\w)', re.I), 'триллионов'),
    (re.compile(r'(?<!\w)(тнг|тг)\.?(?!\w)', re.I), 'тенге'),
    (re.compile(r'(?<!\w)(пп)\.(?=\s*\d)', re.I), 'подпункт'),
    (re.compile(r'(?<!\w)(ст)\.(?=\s*\d)', re.I), 'статья'),
    (re.compile(r'(?<!\w)(п)\.(?=\s*\d)', re.I), 'пункт'),
    (re.compile(r'(?<!\w)(ч)\.(?=\s*\d)', re.I), 'часть'),
)


def speakable(text: str) -> str:
    """Подготовка текста к озвучке для любого голоса: сокращения — словами, числа остаются цифрами.
    Если после «тыс.» начинается новое предложение, точка сохраняется."""
    if not isinstance(text, str):
        return text
    for rx, word in _ABBR:
        def put(m, word=word):
            dot = m.group(0).endswith('.') and bool(re.match(r'\s+[А-ЯЁA-Z]|\s*$', text[m.end():])) and word[0].islower() \
                and rx_sentence_end(word)
            out = word.capitalize() if m.group(1)[0].isupper() else word
            return out + ('.' if dot else '')
        text = rx.sub(put, text)
    return text


def rx_sentence_end(word):
    return word in ('тысяч', 'миллионов', 'миллиардов', 'триллионов', 'тенге')


def _engine(voice) -> str:
    return getattr(voice, 'cache_key', None) or type(voice).__name__


def _family(engine):
    return str(engine or '').split(':', 1)[0]


def _cached_seconds(wav: Path, meta: Path, engine: str):
    try:
        data = json.loads(meta.read_text('utf-8'))
        if data.get('engine') == engine and wav.is_file() and isinstance(data.get('seconds'), (int, float)):
            return float(data['seconds'])
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _gap(i, n):
    """Тишина вокруг речи сцены: перед первой — вдох, после каждой, кроме последней, — пауза."""
    return (LEAD if i == 0 else 0.0) + (PAUSE if i < n - 1 else 0.0)


def _post_speed(voice, out: Path, seconds: float) -> float:
    """Голоса с кэшем «сырого» звука (ElevenLabs): скорость накладывается после чтения кэша; длительность — по результату."""
    speed = getattr(voice, 'speed', 1.0) or 1.0
    if not getattr(voice, 'post_speed', False) or abs(speed - 1.0) < 1e-9:
        return seconds
    raw = out.with_name(out.name + '.raw.wav')
    out.replace(raw)
    try:
        _to_wav(raw, out, speed)
        return duration(out)
    finally:
        raw.unlink(missing_ok=True)


def _spoken(sc):
    """Что уйдёт в голос: готовая речь сцены (числа словами), иначе voice; None, если текста нет."""
    if not isinstance(sc['voice'], str):
        return None
    speech = sc.get('speech')
    return speech if isinstance(speech, str) and speech.strip() else sc['voice']


def voice_scenes(script: dict, voice, folder: Path, cache: Path = None) -> list[float]:
    """Озвучка по сценам в folder/scene-<i>.wav. С cache звук сцены берётся из кэша, если голос и текст
    те же (ключ — голос и текст), и озвучивается заново только изменённая сцена: кредиты ElevenLabs не тратятся зря."""
    folder = Path(folder)
    try:
        scenes = [_spoken(sc) for sc in script['scenes']]
    except (KeyError, TypeError):
        raise ValueError('В сценарии нет текста для озвучки') from None
    if None in scenes:
        raise ValueError('В сценарии нет текста для озвучки')
    folder.mkdir(parents=True, exist_ok=True)
    engine = _engine(voice)
    started = time.time()
    if cache is not None:
        cache = Path(cache)
        cache.mkdir(parents=True, exist_ok=True)
    result, used = [], set()
    for i, text in enumerate(scenes):
        text = speakable(text)
        pronounce = getattr(voice, 'pronounce', None)
        if callable(pronounce):
            text = pronounce(text)      # до ключа кэша: смена произношения озвучивает сцену заново
        out = folder / f'scene-{i}.wav'
        if cache is None:
            result.append(_post_speed(voice, out, voice.synth(text, out)) + _gap(i, len(scenes)))
            continue
        name = hashlib.sha256(f'{engine}\n{text}'.encode('utf-8')).hexdigest()[:40]
        used.add(name)
        wav, meta = cache / f'{name}.wav', cache / f'{name}.json'
        seconds = _cached_seconds(wav, meta, engine)
        if seconds is None:
            seconds = voice.synth(text, out)
            for src, dst, write in ((out, wav, None), (None, meta, json.dumps({'engine': engine, 'seconds': seconds}))):
                tmp = cache / f'.{dst.name}.part'
                if write is None:
                    shutil.copyfile(src, tmp)
                else:
                    tmp.write_text(write, 'utf-8')
                tmp.replace(dst)     # запись о длительности — после звука: есть запись, значит звук целый
        else:
            shutil.copyfile(wav, out)
        result.append(_post_speed(voice, out, seconds) + _gap(i, len(scenes)))
    if cache is not None:     # звук, который больше не нужен: этого голоса — сцены, которых нет; чужого голоса — старше этой сборки
        for meta in cache.glob('*.json'):
            wav = cache / f'{meta.stem}.wav'
            try:
                data = json.loads(meta.read_text('utf-8'))
                other = data.get('engine') != engine
                if other and _family(data.get('engine')) != _family(engine):
                    continue      # чужое семейство: черновой голос не стирает оплаченную озвучку ElevenLabs
                old = meta.stat().st_mtime < started
            except (OSError, ValueError, AttributeError):
                continue
            if (other and old) or (not other and meta.stem not in used):
                wav.unlink(missing_ok=True)
                meta.unlink(missing_ok=True)
    return result

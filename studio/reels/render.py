"""Сборка ролика Reels: атлас слоёв снимает Chrome, анимацию и звук собирает ffmpeg.

В ffmpeg этой машины нет drawtext и libass, поэтому весь текст рисует Chrome: один снимок
высокой страницы-атласа (templates.atlas_html), дальше ffmpeg вырезает слои (crop), повторяет
каждый кадр на длину сцены (loop) и накладывает их по времени (overlay с enable). Сцена
пересобирается так же целиком: новый атлас и compose, это быстро. Случайности нет нигде,
поэтому одинаковый сценарий даёт одинаковые кадры.
"""
import math
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

from . import looks
from .templates import WIDTH, atlas_html
import json

from .voice import FFMPEG, FFPROBE, LEAD, duration

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
FPS = 30
RATE = 44100
ENTER = 0.3          # вход текста: проявление и сдвиг
SHIFT = 12
COUNT_TIME = 0.8     # счётчик числа
MARK_AT, MARK_TIME = 0.3, 0.5    # подсветка слов
XFADE = 0.25         # переход между сценами
POSTER_AT = 0.5
PAGE = 16000         # выше одного снимка Chrome не снимаем: атлас режется на страницы
CHROME_TIMEOUT = 90
FFMPEG_TIMEOUT = 600
FAIL = 'Не удалось собрать ролик'
_NAME = re.compile(r'[A-Za-z0-9_-]{1,64}')


class RenderError(ValueError):
    """Ошибка сборки; detail — хвост вывода Chrome или ffmpeg для журнала."""

    def __init__(self, detail=''):
        super().__init__(FAIL)
        self.detail = detail


def _kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)      # Chrome порождает помощников: гасим всю группу
    except (OSError, ProcessLookupError):
        proc.kill()


def _run(args, timeout):
    """Запуск в своей группе процессов: по таймауту убиваем и сам процесс, и его помощников."""
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        raise RenderError(str(exc)) from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.communicate()
        raise RenderError(f'Время вышло ({timeout} с)') from None
    except BaseException:
        _kill_group(proc)
        proc.wait()
        raise
    if proc.returncode:
        raise RenderError((err or b'').decode('utf-8', 'replace')[-2000:])
    return subprocess.CompletedProcess(args, 0, out, err)


def shoot(html: str, height: int, out: Path):
    """Снимок страницы 1080×height с прозрачным фоном (PNG с альфа-каналом)."""
    out = Path(out).resolve()
    with tempfile.TemporaryDirectory(prefix='reel-chrome-') as tmp:
        page = Path(tmp) / 'atlas.html'
        page.write_text(html, encoding='utf-8')
        _run([CHROME, '--headless=new', f'--screenshot={out}', f'--window-size={WIDTH},{int(height)}',
              '--default-background-color=00000000', '--hide-scrollbars', '--force-device-scale-factor=1',
              '--disable-gpu', f'--user-data-dir={Path(tmp) / "profile"}', '--no-first-run',
              '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
              '--disable-component-update', '--disable-sync', '--mute-audio', '--virtual-time-budget=10000',
              page.as_uri()], CHROME_TIMEOUT)
    if not out.is_file() or out.stat().st_size == 0:
        raise RenderError('Chrome не сохранил снимок')
    return out


def _shoot_atlas(html, height, folder):
    """Атлас целиком; если он выше PAGE, снимается по страницам (сдвигом той же страницы) и склеивается."""
    atlas = folder / 'atlas.png'
    if height <= PAGE:
        return shoot(html, height, atlas)
    pages = []
    for k, top in enumerate(range(0, height, PAGE)):
        shifted = html.replace('</head>', f'<style>#atlas{{transform:translateY(-{top}px)}}</style></head>', 1)
        pages.append(shoot(shifted, min(PAGE, height - top), folder / f'page-{k}.png'))
    args = [FFMPEG, '-v', 'error', '-y']
    for page in pages:
        args += ['-i', str(page)]
    args += ['-filter_complex', ''.join(f'[{k}:v]' for k in range(len(pages))) + f'vstack=inputs={len(pages)},format=rgba',
             '-frames:v', '1', str(atlas)]
    _run(args, FFMPEG_TIMEOUT)
    return atlas


def _between(a, b):
    """Окно показа по кадрам: границы на серединах между кадрами, чтобы два слоя не совпали в одном кадре."""
    return f"between(t,{(round(a * FPS) - 0.5) / FPS:.4f},{(round(b * FPS) - 0.5) / FPS:.4f})"


def compose(atlas: Path, layers, durations, wavs, out: Path, look='static') -> float:
    """Собирает MP4 из атласа и WAV сцен; возвращает длительность ролика в секундах.
    look — оформление: static (по умолчанию), cartoon или kinetic (анимация в looks.py)."""
    xfade = XFADE if look == 'static' else looks.XFADE[look]
    n = len(durations)
    if n == 0 or len(wavs) != n:
        raise ValueError('Звук не совпадает со сценами')
    bounds, total = [0], 0.0
    for seconds in durations:
        total += float(seconds)
        bounds.append(round(total * FPS))
    if any(b <= a for a, b in zip(bounds, bounds[1:])):
        raise ValueError('Сцена без длительности')
    tail = math.ceil(xfade * FPS)
    lengths = [bounds[i + 1] - bounds[i] + (tail if i < n - 1 else 0) for i in range(n)]

    graph = [f'[0:v]split={len(layers)}' + ''.join(f'[u{k}]' for k in range(len(layers)))]
    for k, layer in enumerate(layers):
        if layer.get('file'):
            graph.append(f'[u{k}]nullsink')      # слой-иллюстрация берётся из файла, а не из атласа
    files = []      # иллюстрации оформлений: отдельные входы ffmpeg после атласа и звука
    for layer in layers:
        if layer.get('file') and layer['file'] not in files:
            files.append(layer['file'])
    pool = {}
    for f in files:
        n_use = sum(1 for l in layers if l.get('file') == f)
        idx = files.index(f) + 2
        graph.append(f'[{idx}:v]split={n_use}' + ''.join(f'[a{idx}_{u}]' for u in range(n_use)))
        pool[f] = [f'a{idx}_{u}' for u in range(n_use)]
    made = []

    def asset(layer, chain, crop, fmt):
        """Поток иллюстрации сцены: цепочка по одному кадру, затем повтор на длину сцены (и обрезка crop)."""
        label = pool[layer['file']].pop(0)
        out = f'as{len(made)}'
        made.append(out)
        graph.append(f"[{label}]{chain},format={fmt},loop=loop=-1:size=1:start=0,settb=1/{FPS},setpts=N,"
                     f"trim=end_frame={lengths[layer['scene']]}" + (f',{crop}' if crop else '') + f'[{out}]')
        return out

    def still(k, layer, fmt):
        frames = lengths[layer['scene']]
        graph.append(f"[u{k}]crop={layer.get('w', WIDTH)}:{layer['h']}:0:{layer['y']},format={fmt},"
                     f"loop=loop=-1:size=1:start=0,settb=1/{FPS},setpts=N,trim=end_frame={frames}[c{k}]")
        return f'c{k}'

    scenes = []
    for i in range(n):
        mine = [(k, l) for k, l in enumerate(layers) if l['scene'] == i]
        if look != 'static':
            scenes.append(looks.scene_filters(look, i, mine, graph, still, lengths[i], bounds[i] / FPS, FPS, asset))
            continue
        by = {l['name']: (k, l) for k, l in mine}
        if 'bg' not in by:
            raise ValueError('Нет фона сцены')
        cur = still(by['bg'][0], by['bg'][1], 'yuv420p')
        step = 0

        def put(src, at, extra=''):
            nonlocal cur, step
            label = f's{i}_{step}'
            graph.append(f"[{cur}][{src}]overlay=x=0:y={at}{extra}[{label}]")
            cur, step = label, step + 1

        if 'text' in by:
            k, l = by['text']
            src = still(k, l, 'yuva420p')
            graph.append(f'[{src}]fade=t=in:st=0:d={ENTER}:alpha=1[{src}f]')
            put(f'{src}f', f"'{l['at']}+{SHIFT}*max(0,1-t/{ENTER})'")
        if 'accent' in by:
            k, l = by['accent']
            src = still(k, l, 'yuva420p')
            graph.append(f'[{src}]fade=t=in:st={MARK_AT}:d={MARK_TIME}:alpha=1[{src}f]')
            put(f'{src}f', l['at'])
        counts = sorted((int(l['name'][6:]), k, l) for k, l in mine if l['name'].startswith('count-'))
        for j, (_, k, l) in enumerate(counts):
            a = COUNT_TIME * j / len(counts) if j else -1
            b = COUNT_TIME * (j + 1) / len(counts) if j < len(counts) - 1 else lengths[i] / FPS + 1
            put(still(k, l, 'yuva420p'), l['at'], f":enable='{_between(a, b)}'")
        subs = sorted((int(l['name'][4:]), k, l) for k, l in mine if l['name'].startswith('sub-'))
        for _, k, l in subs:
            put(still(k, l, 'yuva420p'), l['at'], f":enable='{_between(l['a'], l['b'])}'")
        scenes.append(cur)

    video = scenes[0]
    for i in range(1, n):
        label = f'x{i}'
        kind = 'fade' if look == 'static' else looks.TRANSITIONS[look][(i - 1) % len(looks.TRANSITIONS[look])]
        graph.append(f'[{video}][{scenes[i]}]xfade=transition={kind}:duration={xfade}:offset={bounds[i] / FPS:.6f}[{label}]')
        video = label
    graph.append(f'[{video}]format=yuv420p[vout]')

    out = Path(out)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.audio-') as tmp:
        track = Path(tmp) / 'voice.wav'
        voice_track(wavs, bounds, track)
        mastered = Path(tmp) / 'mastered.wav'
        master_audio(track, mastered, draft=out.stem.startswith('draft'))
        args = [FFMPEG, '-v', 'error', '-y', '-i', str(atlas), '-i', str(mastered),
                *[a for f in files for a in ('-i', str(looks.ASSETS / f))],
                '-filter_complex', ';'.join(graph), '-map', '[vout]', '-map', '1:a',
                '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-r', str(FPS),
                '-c:a', 'aac', '-b:a', AUDIO_BITRATE, '-ar', str(RATE), '-t', f'{bounds[-1] / FPS:.6f}',
                '-movflags', '+faststart', str(out)]
        _run(args, FFMPEG_TIMEOUT)
    return duration(out)


AUDIO_BITRATE = '192k'
LOUDNESS = {'I': -14, 'TP': -1.5, 'LRA': 7}       # норма Instagram/Reels
MASTER_CHAIN = ('highpass=f=80,acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2,'
                'equalizer=f=3500:t=q:w=1:g=2.5,'
                'alimiter=limit=0.3:attack=3:release=40:level=0')     # срезает редкие пики: без этого loudnorm упирается в true peak и не добирает до -14


def voice_track(wavs, bounds, out: Path):
    """Один звуковой трек на весь ролик: речь сцен, тишина до длины сцены, короткий вдох перед хуком."""
    n = len(wavs)
    graph = []
    for i in range(n):
        samples = (bounds[i + 1] - bounds[i]) * RATE // FPS
        lead = f'adelay={round(LEAD * 1000)}:all=1,' if i == 0 else ''
        graph.append(f'[{i}:a]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=mono,{lead}'
                     f'apad,atrim=end_sample={samples}[a{i}]')
    graph.append(''.join(f'[a{i}]' for i in range(n)) + f'concat=n={n}:v=0:a=1[aout]')
    args = [FFMPEG, '-v', 'error', '-y']
    for wav in wavs:
        args += ['-i', str(wav)]
    args += ['-filter_complex', ';'.join(graph), '-map', '[aout]', '-c:a', 'pcm_s16le', '-ar', str(RATE), str(out)]
    _run(args, FFMPEG_TIMEOUT)


def master_audio(src: Path, out: Path, draft=False):
    """Мастеринг всего трека разом: фильтр низов, лёгкая компрессия, чуть присутствия, громкость -14 LUFS.
    Чистовая сборка — loudnorm в два прохода (замер, затем точная подгонка); черновик — в один."""
    target = f"I={LOUDNESS['I']}:TP={LOUDNESS['TP']}:LRA={LOUDNESS['LRA']}"
    base = [FFMPEG, '-v', 'info', '-y', '-i', str(src), '-af']
    tail = ['-ar', str(RATE), '-ac', '1', '-c:a', 'pcm_s16le', str(out)]
    if draft:
        _run(base + [f'{MASTER_CHAIN},loudnorm={target}'] + tail, FFMPEG_TIMEOUT)
        return
    done = _run([FFMPEG, '-v', 'info', '-y', '-i', str(src), '-af', f'{MASTER_CHAIN},loudnorm={target}:print_format=json',
                 '-f', 'null', '-'], FFMPEG_TIMEOUT)
    text = (done.stderr or b'').decode('utf-8', 'replace')
    try:
        m = json.loads(text[text.rindex('{'):text.rindex('}') + 1])
        measured = ':'.join(f'measured_{k}={float(m[f"input_{k.lower()}"] if k != "thresh" else m["input_thresh"])}'
                            for k in ('I', 'TP', 'LRA', 'thresh'))
        offset = float(m['target_offset'])
    except (ValueError, KeyError):
        raise RenderError('Не удалось измерить громкость звука') from None
    _run(base + [f'{MASTER_CHAIN},loudnorm={target}:{measured}:offset={offset}:linear=true'] + tail, FFMPEG_TIMEOUT)


def render(script, wavs, durations, style, folder: Path, name: str) -> dict:
    """Ролик целиком в folder/<name>.mp4 и его первый кадр в folder/<name>-poster.jpg (кадр 0,5 с).

    Готовые файлы заменяются только после удачной сборки; временные файлы убираются.
    """
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError('Неверное имя ролика')
    if len(wavs) != len(durations):
        raise ValueError('Звук не совпадает со сценами')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Длительность сцены берётся из звука; если звук длиннее, сцену удлиняем, а не режем речь (atrim).
    durations = [max(float(d), duration(Path(w))) for d, w in zip(durations, wavs)]
    html, layers = atlas_html(script, durations, style)
    height = max(l['y'] + l['h'] for l in layers)
    with tempfile.TemporaryDirectory(dir=folder, prefix='.render-') as tmp:
        tmp = Path(tmp)
        atlas = _shoot_atlas(html, height, tmp)
        video = tmp / f'{name}.mp4'
        look = (style or {}).get('look')
        look = look if look in ('cartoon', 'kinetic') else 'static'
        seconds = compose(atlas, layers, durations, wavs, video, **({} if look == 'static' else {'look': look}))
        poster = tmp / f'{name}-poster.jpg'
        _run([FFMPEG, '-v', 'error', '-y', '-ss', f'{min(POSTER_AT, seconds / 2):.3f}', '-i', str(video), '-frames:v', '1',
              '-q:v', '2', str(poster)], FFMPEG_TIMEOUT)
        os.replace(video, folder / f'{name}.mp4')
        os.replace(poster, folder / poster.name)
    return {'video': f'{name}.mp4', 'poster': poster.name, 'duration': round(seconds, 3),
            'durations': durations}

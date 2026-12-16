"""Оформления Reels, кроме «Статичного»: «Персонаж» (внутренний id cartoon) и «Кинетика» (kinetic).

«Статичный» остаётся в templates.py и render.py без изменений. Здесь тот же принцип: текст и плашки
рисует Chrome в одном атласе слоёв (в ffmpeg этой машины нет drawtext и libass), а ffmpeg двигает
слои выражениями overlay от времени, окнами enable и переходами xfade. Случайности нет: одинаковый
сценарий даёт одинаковый атлас и одинаковые кадры.

Персонаж: иллюстрированный ведущий (юрист, studio/reels/assets/presenter) на фоне кабинета или города.
Иллюстрации (фон и позы) ffmpeg берёт прямо из файлов отдельными входами: слои атласа с ключом file.
Поза зависит от типа сцены, въезжает справа, только если сменилась; ведущий дышит и кивает, пока звучит
голос; фон медленно плывёт. Карточка с текстом — чистая белая, всплывает с плавным замедлением.
Кинетика: фон каждой сцены своего цвета (три цвета по кругу), крупный текст въезжает справа, под
заголовком выезжает полоса акцента, субтитры крупные на плашке.
"""
import math
from pathlib import Path

from .templates import (BOX_H, BOX_W, GAP, LABEL_TOP, LAYER_W, MIN_SIZE, PAD, SIDE, STEP, WIDTH, HEIGHT, _Block,
                        _block_html, _esc, _fit, _FIT_JS, _phrase_times, _scene_blocks, bind, counter_values, pick_label)

LOOKS = ('static', 'cartoon', 'kinetic')
LOOK_NAMES = {'static': 'Статичный', 'cartoon': 'Персонаж', 'kinetic': 'Кинетика'}
DEFAULT_LOOK = 'static'
ASSETS = Path(__file__).parent / 'assets' / 'presenter'

INK = '#10233a'
TEAL = '#0f5c6b'
CORAL = '#d9533b'
MUSTARD = '#e9b949'
POSTER = "Poster, Inter, sans-serif"
INTER = "Inter, sans-serif"

# ---------- персонаж: раскладка кадра ----------
POSE_W, POSE_H = 560, 840                 # иллюстрация 1024x1536 в кадре
POSE_X, POSE_Y = 590, 1110                # левый верх; справа 70 px уходят под кнопки Instagram, низ — под подпись
FACE = (0.12, 0.0, 0.78, 0.30)            # где у ведущего голова и руки (доли кадра позы): сюда текст не заходит
POSES = {'hook': 'wave', 'number': 'wow', 'quote': 'read', 'compare': 'explain', 'myth': 'doubt', 'calc': 'calc',
         'outro': 'thumbs'}
CITY_SCENES = ('hook', 'outro')
CARD_TOP, CARD_BOTTOM = 250, 1100         # границы слоя карточки (с запасом на тень)
CARD_W, CARD_PAD, CARD_RADIUS = 860, 40, 28
CARD_INNER = CARD_W - 2 * CARD_PAD
CARD_SHADOW = 44                          # запас слоя под мягкую тень
CARD_GAP, CARD_MIN = 26, 40
CARD_ROOM = CARD_BOTTOM - CARD_TOP - 2 * CARD_SHADOW - 2 * CARD_PAD
SUB_X, SUB_W, SUB_MID = SIDE, POSE_X - 30, 1310     # субтитры слева от ведущего: слой шириной 560 от левого края
SUB_INNER = SUB_W - SIDE - 2 * 22 - 8

# ---------- кинетика ----------
KIN_ROOM = BOX_H - 60                     # под текстом остаётся место для полосы акцента
KIN_BAR_W, KIN_BAR_H, KIN_BAR_GAP = 300, 16, 34
KIN_SUB_INNER = 796
SCHEMES = (   # фон, текст, акцент, цвет подсветки слов, текст на подсветке
    ('#ffd23f', '#14110f', '#e63946', '#e63946', '#ffffff'),
    ('#14110f', '#fff8e7', '#ffd23f', '#ffd23f', '#14110f'),
    ('#2f6bff', '#ffffff', '#ffd23f', '#ffd23f', '#14110f'),
)

# ---------- анимация ----------
ENTER = 0.3
MARK_AT = 0.3
RISE, RISE_DY = 0.5, 30           # карточка: время и высота подъёма (без отскока)
POSE_IN, POSE_DX = 0.8, 560       # въезд позы справа
BREATH, BREATH_T = 4, 3.0         # дыхание: амплитуда, период
NOD, NOD_HZ = 5, 1.8              # кивок, пока звучит голос
DRIFT_T = 34                      # период дрейфа фона
BG_W, BG_H = 1140, 2028           # фон чуть крупнее кадра: запас на дрейф
XFADE = {'cartoon': 0.3, 'kinetic': 0.3}
TRANSITIONS = {'cartoon': ('fade',), 'kinetic': ('slideleft', 'wipeleft')}


def valid_look(value):
    return value if isinstance(value, str) and value in LOOKS else None


def pose_of(scene):
    return POSES.get((scene or {}).get('type'), 'wave')


def bg_of(scene):
    return 'bg-city.png' if (scene or {}).get('type') in CITY_SCENES else 'bg-office.png'


# ---------- CSS ----------

def _cartoon_css():
    return f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ background: transparent; width: {WIDTH}px; overflow: hidden; }}
body {{ font-family: {INTER}; color: {INK}; font-variant-numeric: lining-nums; -webkit-font-smoothing: antialiased;
  font-kerning: normal; hyphens: none; overflow-wrap: normal; }}
.layer {{ position: relative; width: {LAYER_W}px; overflow: hidden; padding: {CARD_SHADOW}px 0 {CARD_SHADOW}px {SIDE}px; }}
.raw {{ position: relative; width: {WIDTH}px; overflow: hidden; }}
.shade {{ background: linear-gradient(180deg, rgba(8,24,40,.5) 0%, rgba(8,24,40,.14) 16%, rgba(8,24,40,0) 38%,
  rgba(8,24,40,0) 60%, rgba(8,24,40,.34) 100%); }}
.label-mark {{ position: absolute; left: {SIDE}px; top: {LABEL_TOP}px; max-width: {BOX_W}px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; font-size: 27px; font-weight: 600; letter-spacing: .02em; color: #ffffff;
  background: rgba(10,30,48,.62); border-radius: 22px; padding: 7px 22px; }}
.card {{ position: relative; width: {CARD_W}px; display: flex; flex-direction: column; gap: {CARD_GAP}px; padding: {CARD_PAD}px;
  background: #ffffff; border-radius: {CARD_RADIUS}px; box-shadow: 0 14px 34px rgba(6,22,38,.34), 0 2px 6px rgba(6,22,38,.18); }}
.card::before {{ content: ""; position: absolute; left: {CARD_PAD}px; top: 0; width: 72px; height: 7px; border-radius: 0 0 5px 5px;
  background: {TEAL}; }}
.card > div {{ width: {CARD_INNER}px; flex: none; }}
.title, .outro, .screen, .num, .calc {{ font-weight: 700; letter-spacing: -.01em; text-wrap: balance; color: {INK}; }}
.screen {{ color: {TEAL}; }}
.num {{ color: {TEAL}; white-space: nowrap; font-variant-numeric: tabular-nums lining-nums; letter-spacing: -.02em; }}
.quote, .myth, .norm {{ font-weight: 600; color: {INK}; }}
.myth {{ color: #6b7a86; }}
.label {{ font-weight: 600; color: #3b4d5e; }}
.ref {{ font-weight: 600; color: #6b7a86; }}
.calc b {{ color: {CORAL}; font-weight: inherit; }}
.tag {{ font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: #6b7a86; }}
.tag.hot {{ color: {CORAL}; }}
mark {{ background: none; color: inherit; padding: 0 .12em; margin: 0 -.12em; border-radius: .18em;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }}
.ghost .card {{ background: none; box-shadow: none; }}
.ghost .card::before {{ background: none; }}
.ghost, .ghost *:not(mark) {{ color: transparent !important; }}
.ghost mark {{ background: {MUSTARD}; color: {INK} !important; }}
.sub {{ width: {SUB_W}px; display: flex; flex-direction: column; align-items: flex-start; padding: {PAD}px 0 {PAD}px {SIDE}px; }}
.sub .chip {{ background: rgba(10,30,48,.84); border-radius: 22px; padding: 16px 22px; max-width: {SUB_W - SIDE}px;
  box-shadow: 0 6px 18px rgba(6,22,38,.3); }}
.sub .chip > div {{ font-weight: 700; color: #ffffff; text-wrap: balance; letter-spacing: -.005em; }}
"""



SLIDE, SLIDE_DX = 0.4, 460        # кинетика: время и дальность въезда текста справа
def _kinetic_css():
    scheme = ''.join(f'.s{k} {{ --bg: {bg}; --fg: {fg}; --ac: {ac}; --hl: {hl}; --hlfg: {hf}; }}\n'
                     for k, (bg, fg, ac, hl, hf) in enumerate(SCHEMES))
    return f"""
@font-face {{ font-family: Poster; src: local("HelveticaNeue-CondensedBlack"), local("Helvetica Neue Condensed Black"); }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ background: transparent; width: {WIDTH}px; overflow: hidden; }}
body {{ font-family: {INTER}; font-variant-numeric: lining-nums; -webkit-font-smoothing: antialiased;
  font-kerning: normal; hyphens: none; overflow-wrap: normal; }}
{scheme}
.layer {{ position: relative; width: {LAYER_W}px; overflow: hidden; padding: {PAD}px 0 {PAD}px {SIDE}px; display: flex;
  flex-direction: column; gap: {GAP}px; color: var(--fg); }}
.layer > div {{ width: {BOX_W}px; flex: none; }}
.raw {{ position: relative; width: {WIDTH}px; overflow: hidden; }}
.bg {{ width: {WIDTH}px; padding: 0; display: block; }}
.bg .rule {{ position: absolute; left: {SIDE}px; top: 150px; width: 140px; height: 12px; background: var(--ac); }}
.bg .disc {{ position: absolute; right: -300px; bottom: -260px; width: 900px; height: 900px; border-radius: 50%;
  background: color-mix(in srgb, var(--fg) 8%, transparent); }}
.bg .label-mark {{ position: absolute; left: {SIDE}px; top: {LABEL_TOP}px; max-width: {BOX_W}px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; font-size: 28px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: var(--fg); }}
.title, .outro, .screen, .num, .calc {{ font-family: {POSTER}; font-weight: 900; text-transform: uppercase; letter-spacing: .005em;
  text-wrap: balance; }}
.num {{ color: var(--ac); white-space: nowrap; font-variant-numeric: tabular-nums lining-nums; }}
.quote, .myth, .norm {{ font-weight: 700; }}
.myth {{ color: color-mix(in srgb, var(--fg) 62%, var(--bg)); }}
.label {{ font-weight: 700; }}
.ref {{ font-weight: 600; color: color-mix(in srgb, var(--fg) 65%, var(--bg)); }}
.calc b {{ color: var(--ac); font-weight: inherit; }}
.tag {{ font-weight: 800; letter-spacing: .1em; text-transform: uppercase; color: color-mix(in srgb, var(--fg) 65%, var(--bg)); }}
.tag.hot {{ color: var(--ac); }}
mark {{ background: none; color: inherit; padding: 0 .08em; margin: 0 -.08em; border-radius: .1em;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }}
.ghost, .ghost *:not(mark) {{ color: transparent !important; }}
.ghost mark {{ background: var(--hl); color: var(--hlfg) !important; }}
.bar {{ padding: {PAD}px 0 {PAD}px {SIDE}px; }}
.bar i {{ display: block; width: {KIN_BAR_W}px; height: {KIN_BAR_H}px; background: var(--ac); border-radius: 3px; }}
.sub {{ display: flex; flex-direction: column; align-items: center; padding: {PAD}px 0 {PAD}px {SIDE}px; }}
.sub .chip {{ background: var(--fg); padding: 10px 26px; max-width: {BOX_W}px; }}
.sub .chip > div {{ font-weight: 800; text-align: center; color: var(--bg); text-wrap: balance; }}
"""


# ---------- атлас ----------


# ---------- атлас ----------

def _doc(css, parts):
    return (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><style>{css}</style></head>'
            f'<body><main id="atlas">{"".join(parts)}</main>{_FIT_JS}</body></html>')


def _sub_block(text, tops, inner, lines=2):
    block = _Block('', bind(text), INTER, tops[0], MIN_SIZE, lh=1.18)
    for size in range(tops[0], tops[1] - 1, -STEP):
        block.size, block.height = size, block.measure(size, inner) or 0
        if block.height and block.height <= lines * math.ceil(size * 1.18):
            break
    if not block.height:
        block.height = (lines + 1) * math.ceil(block.size * 1.18)
    return block


def _talk_window(scene, seconds):
    """Когда звучит голос сцены: от первой фразы до конца звука (без паузы в конце); None — голоса нет."""
    from .voice import PAUSE
    times = _phrase_times(scene.get('voice'), seconds)
    if not times:
        return None
    sound = seconds - PAUSE if seconds > PAUSE * 2 else seconds
    return [times[0][1], round(min(times[-1][2], sound), 3)]


class _Atlas:
    """Стопка слоёв атласа: HTML-части и список слоёв в формате templates.atlas_html."""

    def __init__(self):
        self.parts, self.layers, self.y = [], [], 0

    def raw(self, content, height, name, at, scene=None, **extra):
        """Служебный слой, общий для всех сцен (фон, затемнение): записи повторяются по сценам."""
        self.parts.append(f'<section class="raw{" bg" if name.startswith("bg") else ""}" style="height:{height}px">{content}</section>')
        entry = {'name': name, 'y': self.y, 'h': height, 'w': extra.pop('w', WIDTH), 'at': at, **extra}
        self.y += height
        return entry

    def add(self, scene, name, content, height, at, cls='layer', **extra):
        self.parts.append(f'<section class="{cls}" style="height:{height}px">{content}</section>')
        self.layers.append({'scene': scene, 'name': name, 'y': self.y, 'h': height, 'w': LAYER_W, 'at': int(at), **extra})
        self.y += height




def atlas_cartoon(script, durations, style):
    scenes = script.get('scenes') or []
    if len(durations) != len(scenes):
        raise ValueError('Длительности не совпадают со сценами')
    st = {'font': INTER, 'body': INTER, 'quote': INTER, 'upper': False, 'label': (style or {}).get('label', pick_label())}
    a = _Atlas()
    label = f'<div class="label-mark">{_esc(st["label"])}</div>' if st.get('label') else ''
    shade = a.raw(label, HEIGHT, 'shade', 0)
    a.parts[-1] = a.parts[-1].replace('class="raw"', 'class="raw shade"', 1)
    shade['deco'] = True
    prev = None
    for i, (scene, seconds) in enumerate(zip(scenes, durations)):
        scene = scene if isinstance(scene, dict) else {}
        pose = pose_of(scene)
        a.layers.append({'scene': i, 'name': 'bg', 'file': bg_of(scene), 'y': 0, 'h': HEIGHT, 'w': WIDTH, 'at': 0, 'deco': True})
        a.layers.append({'scene': i, **shade})
        a.layers.append({'scene': i, 'name': 'pose', 'file': pose + '.png', 'pose': pose, 'enter': pose != prev,
                         'y': 0, 'h': POSE_H, 'w': POSE_W, 'at': POSE_Y, 'ax': POSE_X, 'talk': _talk_window(scene, seconds),
                         'face': [POSE_X + round(FACE[0] * POSE_W), POSE_Y + round(FACE[1] * POSE_H),
                                  POSE_X + round(FACE[2] * POSE_W), POSE_Y + round(FACE[3] * POSE_H)]})
        prev = pose
        blocks = _scene_blocks(st, scene)
        for b in blocks:
            b.low = min(b.low, CARD_MIN)
        if blocks and not _fit(blocks, CARD_INNER, CARD_ROOM, CARD_GAP):
            raise ValueError(f'Слишком длинно: сцена {i + 1}')
        content = sum(b.height for b in blocks) + CARD_GAP * max(0, len(blocks) - 1)
        card_h = content + 2 * CARD_PAD
        room = CARD_BOTTOM - CARD_TOP - 2 * CARD_SHADOW
        at = CARD_TOP + int((room - card_h) * 0.3)
        height = card_h + 2 * CARD_SHADOW
        inner = lambda: f'<div class="card">{"".join(_block_html(b, hide=b.slot) for b in blocks)}</div>'
        if blocks:
            a.add(i, 'text', inner(), height, at)
            if any('<mark>' in b.inner for b in blocks):
                a.add(i, 'accent', inner(), height, at, 'layer ghost')
        slot = next((b for b in blocks if b.slot), None)
        if slot:
            offset = CARD_SHADOW + CARD_PAD
            for b in blocks:
                if b is slot:
                    break
                offset += b.height + CARD_GAP
            for k, value in enumerate(counter_values(slot.raw)):
                b = _Block('num', bind(value), slot.family, slot.size, lh=slot.lh, upper=slot.upper, nowrap=True)
                b.size, b.height = slot.size, slot.height
                a.add(i, f'count-{k}', f'<div class="card" style="background:none;box-shadow:none;padding-top:0;padding-bottom:0;'
                      f'height:{slot.height}px"><style>.card::before{{display:none}}</style>{_block_html(b)}</div>',
                      slot.height + 2 * CARD_SHADOW, at + offset - CARD_SHADOW, text=value)
        for k, (phrase, t0, t1) in enumerate(_phrase_times(scene.get('voice'), seconds)):
            block = _sub_block(phrase, (44, 32), SUB_INNER, lines=4)
            h = block.height + 32 + 2 * PAD
            a.add(i, f'sub-{k}', f'<div class="chip">{_block_html(block)}</div>', h, SUB_MID - h // 2, 'layer sub',
                  text=phrase, a=t0, b=t1, w=SUB_W)
    return _doc(_cartoon_css(), a.parts), a.layers


def atlas_kinetic(script, durations, style):
    scenes = script.get('scenes') or []
    if len(durations) != len(scenes):
        raise ValueError('Длительности не совпадают со сценами')
    st = {'font': POSTER, 'body': INTER, 'quote': INTER, 'upper': True, 'label': (style or {}).get('label', pick_label())}
    a = _Atlas()
    label = f'<div class="label-mark">{_esc(st["label"])}</div>' if st.get('label') else ''
    tiles = []
    used = min(len(SCHEMES), max(1, len(scenes)))
    for k in range(used):
        tiles.append(a.raw(f'<div class="s{k}" style="position:absolute;inset:0;background:var(--bg)"><i class="rule"></i><i class="disc"></i>{label}</div>',
                           HEIGHT, f'bg', 0))
    for tile in tiles:
        tile['deco'] = True
    for i, (scene, seconds) in enumerate(zip(scenes, durations)):
        scene = scene if isinstance(scene, dict) else {}
        k = i % len(SCHEMES)
        a.layers.append({'scene': i, **tiles[k % used]})
        blocks = _scene_blocks(st, scene)
        if blocks and not _fit(blocks, BOX_W, KIN_ROOM):
            raise ValueError(f'Слишком длинно: сцена {i + 1}')
        content = sum(b.height for b in blocks) + GAP * max(0, len(blocks) - 1)
        height = content + 2 * PAD
        total = content + (KIN_BAR_GAP + KIN_BAR_H if blocks else 0)
        at = 290 + (BOX_H - total) // 2 - PAD
        cls = f's{k}'
        if blocks:
            a.add(i, 'text', ''.join(_block_html(b, hide=b.slot) for b in blocks), height, at, f'layer {cls}')
            if any('<mark>' in b.inner for b in blocks):
                a.add(i, 'accent', ''.join(_block_html(b, hide=b.slot) for b in blocks), height, at, f'layer ghost {cls}')
            bar_at = at + PAD + content + KIN_BAR_GAP - PAD
            a.add(i, 'bar', '<i></i>', KIN_BAR_H + 2 * PAD, bar_at, f'layer bar {cls}', bar=KIN_BAR_W + SIDE)
        slot = next((b for b in blocks if b.slot), None)
        if slot:
            offset = PAD
            for b in blocks:
                if b is slot:
                    break
                offset += b.height + GAP
            for j, value in enumerate(counter_values(slot.raw)):
                b = _Block('num', bind(value), slot.family, slot.size, lh=slot.lh, upper=slot.upper, nowrap=True)
                b.size, b.height = slot.size, slot.height
                a.add(i, f'count-{j}', _block_html(b), slot.height + 2 * PAD, at + offset - PAD, f'layer {cls}', text=value)
        for j, (phrase, t0, t1) in enumerate(_phrase_times(scene.get('voice'), seconds)):
            block = _sub_block(phrase, (72, 48), KIN_SUB_INNER)
            h = block.height + 20 + 2 * PAD
            a.add(i, f'sub-{j}', f'<div class="chip">{_block_html(block)}</div>', h, 1330 - h // 2, f'layer sub {cls}',
                  text=phrase, a=t0, b=t1)
    return _doc(_kinetic_css(), a.parts), a.layers



def atlas_html(script, durations, style):
    look = (style or {}).get('look')
    if look == 'cartoon':
        return atlas_cartoon(script, durations, style)
    if look == 'kinetic':
        return atlas_kinetic(script, durations, style)
    raise ValueError('Неизвестное оформление')


# ---------- ffmpeg ----------

def _between(a, b, fps):
    return f"between(t,{(round(a * fps) - 0.5) / fps:.4f},{(round(b * fps) - 0.5) / fps:.4f})"


def _ease_out(t, dur):
    """Плавное замедление к концу: доля пути от 0 до 1 (выражение ffmpeg от времени t), без отскока."""
    return f'(1-pow(1-min(1,max(0,({t})/{dur})),3))'


def scene_filters(look, i, mine, graph, still, length, t0, fps, asset=None, enter=ENTER):
    """Фильтры одной сцены нового оформления: слои по порядку, возвращает метку готового кадра.
    asset(layer, chain) — метка потока иллюстрации (отдельный вход ffmpeg) после цепочки chain."""
    by = {l['name']: (k, l) for k, l in mine}
    step = 0
    cur = None

    def put(src, x, y, enable=''):
        nonlocal cur, step
        label = f's{i}_{step}'
        graph.append(f"[{cur}][{src}]overlay=x={x}:y={y}{enable}[{label}]")
        cur, step = label, step + 1

    def fade(src, start=0.0, dur=enter):
        graph.append(f'[{src}]fade=t=in:st={start}:d={dur}:alpha=1[{src}f]')
        return f'{src}f'

    if look == 'cartoon':
        k, l = by['bg']
        gt = f'(t+{t0:.4f})'
        cur = asset(l, f'scale={BG_W}:{BG_H}:flags=lanczos,gblur=sigma=3,eq=brightness=-0.05:saturation=0.92',
                    f"crop=1080:1920:x='30+12*sin(2*PI*{gt}/37)':y='54+36*sin(2*PI*{gt}/{DRIFT_T})'", 'yuv420p')
        k, l = by['shade']
        put(still(k, l, 'yuva420p'), 0, 0)
        k, l = by['pose']
        src = asset(l, f'scale={POSE_W}:{POSE_H}:flags=lanczos', None, 'yuva420p')
        gt = f'(t+{t0:.4f})'
        talk = l.get('talk')
        amp = '0'
        if talk and talk[1] > talk[0]:
            amp = f'min(1,max(0,(t-{talk[0]})/0.25))*min(1,max(0,({talk[1]}-t)/0.25))'
        y = f"'{l['at']}+{BREATH}*sin(2*PI*{gt}/{BREATH_T})+{NOD}*({amp})*sin(2*PI*{NOD_HZ}*t)'"
        x = f"'{l['ax']}+{POSE_DX}*(1-{_ease_out('t', POSE_IN)})'" if l['enter'] else l['ax']
        put(src, x, y)
        moving = lambda l: (0, f"'{l['at']}+{RISE_DY}*(1-{_ease_out('t', RISE)})'")
    else:
        k, l = by['bg']
        cur = still(k, l, 'yuv420p')
        slide = lambda: f"'{SLIDE_DX}*pow(max(0,1-t/{SLIDE}),3)'"
        moving = lambda l: (slide(), l['at'])

    if 'text' in by:
        k, l = by['text']
        put(fade(still(k, l, 'yuva420p'), 0.0, 0.4 if look == 'cartoon' else enter), *moving(l))
    if 'accent' in by:
        k, l = by['accent']
        put(fade(still(k, l, 'yuva420p'), MARK_AT), *moving(l))
    if 'bar' in by and look == 'kinetic':
        k, l = by['bar']
        sweep = f"'-{l['bar']}*pow(max(0,1-max(0,t-0.3)/0.4),3)'"
        put(still(k, l, 'yuva420p'), sweep, l['at'])
    counts = sorted((int(l['name'][6:]), k, l) for k, l in mine if l['name'].startswith('count-'))
    for j, (_, k, l) in enumerate(counts):
        a = 0.8 * j / len(counts) if j else -1
        b = 0.8 * (j + 1) / len(counts) if j < len(counts) - 1 else length / fps + 1
        put(fade(still(k, l, 'yuva420p')), *moving(l), f":enable='{_between(a, b, fps)}'")
    subs = sorted((int(l['name'][4:]), k, l) for k, l in mine if l['name'].startswith('sub-'))
    for _, k, l in subs:
        if look == 'cartoon':
            rise = _ease_out('t-' + str(l['a']), 0.18)
            x, y = 0, f"'{l['at']}+14*(1-{rise})'"
        else:
            x, y = f"'90*pow(max(0,1-(t-{l['a']})/0.14),2)'", l['at']
        put(still(k, l, 'yuva420p'), x, y, f":enable='{_between(l['a'], l['b'], fps)}'")
    return cur

"""Пересборка обложки: двенадцать разных образов в восьми палитрах, варианты листом и выбранный целиком.

Рисует Chrome из HTML без сети и без моделей. Описание обложки (spec) — образ, палитра и четыре текста:
h1 (заголовок), hero (большое число, можно пусто), label (подпись к числу), line (строка внизу).
Одинаковое описание даёт одинаковую картинку. Кегль подбирает сама страница: текст не режется.
"""
import hashlib
import html
import re
import subprocess
import tempfile
from pathlib import Path

from .cover import HEIGHT, LABEL, WIDTH, clean_title

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
PAGE = 9
FIELDS = {'h1': 160, 'hero': 24, 'label': 140, 'line': 180}
LAYOUTS = {'poster': 'Плакат', 'receipt': 'Чек', 'stamp': 'Штамп', 'news': 'Первая полоса', 'giant': 'Гигант', 'sticker': 'Стикер',
           'chat': 'Переписка', 'shapes': 'Геометрия', 'marker': 'Маркер', 'board': 'Табло', 'ticket': 'Билет', 'diagonal': 'Диагональ'}
# фон, текст на фоне, акцент на фоне, бумага, чернила, акцент на бумаге
PALETTES = {
    'fire': ('#d8432b', '#ffffff', '#ffd54a', '#fff6e6', '#1d1512', '#c93420'),
    'sea': ('#0f5c6b', '#ffffff', '#ffb54a', '#eef6f4', '#0c2a31', '#0f5c6b'),
    'lemon': ('#ffd02e', '#16130d', '#c42d19', '#fffdf3', '#16130d', '#c42d19'),
    'forest': ('#1d4a38', '#f6f2e4', '#ff9a6b', '#f6f2e4', '#12281f', '#1d6b4c'),
    'night': ('#14161d', '#f7f5ef', '#ff5a3c', '#f1eee6', '#14161d', '#d93c20'),
    'lilac': ('#4b2e83', '#ffffff', '#ffcf4d', '#f5f0fb', '#241245', '#5b34a8'),
    'sky': ('#bfe0f5', '#10263a', '#c9331b', '#ffffff', '#10263a', '#c9331b'),
    'rose': ('#f6c9c0', '#2b1420', '#a81b34', '#fff8f4', '#2b1420', '#a81b34'),
}

CSS = f"""
@font-face {{ font-family: Black; src: local("HelveticaNeue-CondensedBlack"), local("Helvetica Neue Condensed Black"); }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ background: #fff; overflow: hidden; -webkit-font-smoothing: antialiased; }}
.c {{ position: relative; width: {WIDTH}px; height: {HEIGHT}px; overflow: hidden; background: var(--bg); color: var(--fg);
  font-family: Inter, "Helvetica Neue", sans-serif; }}
.c > *, .abs {{ position: absolute; }}
.f {{ overflow: hidden; overflow-wrap: normal; hyphens: none; text-wrap: balance; }}
.f > span {{ display: block; }}
.one {{ white-space: nowrap; }}
.mark {{ font-size: 28px; font-weight: 700; letter-spacing: .2em; }}
.foot {{ font-size: 30px; font-weight: 500; }}
.bl {{ font-family: Black, "Arial Narrow", sans-serif; text-transform: uppercase; line-height: 1.0; }}
.se {{ font-family: "PT Serif", Georgia, serif; font-weight: 700; line-height: 1.1; }}
.sa {{ font-family: "Helvetica Neue", Inter, sans-serif; font-weight: 700; letter-spacing: -.015em; line-height: 1.08; }}
.mo {{ font-family: "PT Mono", Menlo, monospace; line-height: 1.22; }}
.mid {{ display: flex; flex-direction: column; justify-content: center; }}
.end {{ display: flex; flex-direction: column; justify-content: flex-end; }}
"""

FIT = """<script>
document.querySelectorAll('.f').forEach(function(b){var s=+b.dataset.max,m=+b.dataset.min,t=b.firstElementChild;
 for(;s>=m;s-=2){b.style.fontSize=s+'px';if(t.offsetHeight<=b.clientHeight+1&&t.scrollWidth<=b.clientWidth+1)break;}});
</script>"""


def _e(s):
    return html.escape(s or '', quote=True).replace('\n', '<br>')


def _f(text, x, y, w, h, hi, lo, cls='', css='', raw=False):
    """Текст в рамке: самый крупный кегль от hi до lo, при котором он входит целиком."""
    if not text:
        return ''
    return (f'<div class="f {cls}" data-max="{hi}" data-min="{lo}" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;{css}">'
            f'<span>{text if raw else _e(text)}</span></div>')


def _b(x, y, w, h, css):
    return f'<div style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;{css}"></div>'


def _brand(x, y, css=''):
    return f'<div class="mark" style="left:{x}px;top:{y}px;{css}">{_e(LABEL)}</div>'


def _foot(x, y, css='', text='Разбор в подписи'):
    return f'<div class="foot" style="left:{x}px;top:{y}px;{css}">{_e(text)}</div>'


def _poster(s):
    out = _brand(80, 76, 'color:var(--ac)') + _b(80, 130, 920, 6, 'background:var(--ac)')
    if s['hero']:
        out += _f(s['h1'], 80, 180, 920, 470, 150, 44, 'bl')
        out += _f(s['hero'], 80, 670, 920, 330, 400, 80, 'bl one end', 'color:var(--ac);line-height:.84')
        out += _f(s['label'], 80, 1030, 920, 100, 44, 24, '', 'font-weight:700;line-height:1.15')
        out += _f(s['line'], 80, 1145, 920, 110, 36, 22, '', 'line-height:1.25;opacity:.86')
    else:
        out += _f(s['h1'], 80, 180, 920, 860, 210, 48, 'bl') + _f(s['line'] or s['label'], 80, 1090, 920, 150, 46, 24, '', 'font-weight:600;line-height:1.2')
    return out


def _receipt(s):
    zig = 'conic-gradient(from -45deg at bottom,#0000,#000 1deg 89deg,#0000 90deg) 50%/36px 100%'
    paper = f'<div style="left:150px;top:70px;width:780px;height:1190px;background:var(--pa);transform:rotate(-1.6deg);' \
            f'-webkit-mask:linear-gradient(#000 0 0) top/100% calc(100% - 18px) no-repeat,{zig};box-shadow:0 0 40px #0005"></div>'
    ink = 'color:var(--ink);'
    out = paper + '<div style="inset:0;transform:rotate(-1.6deg);color:var(--ink)">'
    dash = 'border-top:4px dashed var(--ink);opacity:.55'
    inner = f'<div class="abs mo" style="left:210px;top:120px;width:660px;text-align:center;font-size:34px;font-weight:700;letter-spacing:.14em">{_e(LABEL)}</div>'
    inner += f'<div class="abs" style="left:210px;top:190px;width:660px;{dash}"></div>'
    if s['hero']:
        inner += _f(s['h1'], 210, 220, 660, 400, 70, 30, 'abs mo mid', 'font-weight:700;text-align:center')
        inner += f'<div class="abs" style="left:210px;top:645px;width:660px;{dash}"></div>'
        inner += '<div class="abs mo" style="left:210px;top:672px;font-size:40px;font-weight:700">ИТОГО</div>'
        inner += _f(s['hero'], 210, 720, 660, 190, 190, 60, 'abs bl one end', 'color:var(--dk);text-align:right')
        inner += _f(s['label'], 210, 925, 660, 84, 32, 20, 'abs mo', 'text-align:right')
        inner += _f(s['line'], 210, 1020, 660, 84, 28, 18, 'abs mo', 'opacity:.8')
    else:
        inner += _f(s['h1'], 210, 220, 660, 720, 96, 32, 'abs mo mid', 'font-weight:700;text-align:center')
        inner += _f(s['line'] or s['label'], 210, 970, 660, 130, 32, 20, 'abs mo', 'text-align:center;opacity:.85')
    seed = hashlib.sha1((s['h1'] + s['hero']).encode()).digest() * 3
    x, bars = 0, ''
    for v in seed:
        w, g = 3 + v % 4 * 3, 4 + v // 64 * 3
        if x + w > 660:
            break
        bars += f'<i class="abs" style="left:{x}px;top:0;width:{w}px;height:80px;background:var(--ink)"></i>'
        x += w + g
    return out + inner + f'<div class="abs" style="left:210px;top:1125px;width:660px;height:80px">{bars}</div></div>'


def _stamp(s):
    out = _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa)') + _b(60, 60, 960, 1230, 'border:3px solid var(--ink);opacity:.35')
    out += _brand(110, 110, 'color:var(--dk)') + _b(110, 165, 860, 2, 'background:var(--ink)')
    ink = 'color:var(--ink);'
    if not s['hero']:
        return (out + _f(s['h1'], 110, 210, 860, 640, 124, 44, 'se', ink)
                + '<div class="bl" style="right:90px;bottom:215px;padding:26px 44px;border:12px solid var(--dk);border-radius:18px;color:var(--dk);'
                  'font-size:120px;transform:rotate(-9deg);opacity:.9">Разбор</div>'
                + _f(s['line'] or s['label'], 110, 1170, 860, 80, 34, 20, '', ink + 'line-height:1.2'))
    out += _f(s['h1'], 110, 205, 860, 440, 100, 38, 'se', ink)
    out += '<div style="left:120px;top:690px;width:840px;height:400px;transform:rotate(-7deg);border:12px solid var(--dk);border-radius:22px;color:var(--dk);opacity:.92">'
    out += '<div class="abs" style="inset:10px;border:3px solid var(--dk);border-radius:12px"></div>'
    out += _f(s['hero'], 40, 30, 736, 220 if s['label'] else 316, 290, 70, 'abs bl one mid', 'text-align:center')
    out += _f(s['label'], 40, 255, 736, 96, 40, 22, 'abs mid', 'text-align:center;font-weight:800;line-height:1.1') + '</div>'
    return out + _f(s['line'], 110, 1160, 860, 90, 32, 20, '', ink + 'line-height:1.25')


def _news(s):
    ink = 'color:var(--ink);'
    out = _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa)')
    out += f'<div class="se" style="left:70px;top:52px;width:940px;text-align:center;font-size:104px;letter-spacing:.02em;{ink}">{_e(LABEL)}</div>'
    out += _b(70, 182, 940, 12, 'border-top:6px solid var(--ink);border-bottom:2px solid var(--ink)')
    rule = 'background:repeating-linear-gradient(var(--ink) 0 5px,#0000 5px 24px);opacity:.28'
    if s['hero']:
        out += _f(s['h1'], 70, 225, 940, 450, 124, 40, 'se', ink + 'line-height:1.02')
        out += _b(70, 700, 560, 440, 'background:var(--dk)')
        out += _f(s['hero'], 100, 725, 500, 225, 260, 60, 'bl one mid', 'color:#fff')
        out += _f(s['label'], 100, 965, 500, 150, 42, 22, '', 'color:#fff;font-weight:700;line-height:1.15')
        out += _b(665, 704, 345, 437, rule)
    else:
        out += _f(s['h1'], 70, 225, 940, 640, 170, 46, 'se', ink + 'line-height:1.02')
        out += _b(70, 900, 290, 240, rule) + _b(395, 900, 290, 240, rule) + _b(720, 900, 290, 240, rule)
    out += _b(70, 1165, 940, 3, 'background:var(--ink)')
    return out + _f(s['line'] or (not s['hero'] and s['label']) or 'Разбор в подписи', 70, 1190, 940, 110, 36, 22, 'se', ink + 'font-weight:400;font-style:italic;line-height:1.25')


def _giant(s):
    big = s['hero'] or ('?' if s['h1'].rstrip().endswith('?') else '§')
    if s['hero']:
        out = _f(big, 50, 40, 980, 640, 820, 150, 'bl one mid', 'color:var(--ac);text-align:center;line-height:.86')
    else:
        out = f'<div class="se" style="right:-40px;top:-130px;font-size:960px;line-height:1;color:var(--ac)">{big}</div>'
    out += _b(0, 720, WIDTH, 630, 'background:var(--pa)')
    ink = 'color:var(--ink);'
    out += _f(s['label'] if s['hero'] else '', 80, 752, 920, 90, 42, 22, 'mid', 'color:var(--dk);font-weight:800;line-height:1.1')
    top = 860 if s['hero'] and s['label'] else 770
    out += _f(s['h1'], 80, top, 920, 1130 - top, 110, 36, 'sa', ink)
    out += _f(s['line'], 80, 1145, 920, 80, 32, 20, '', ink + 'line-height:1.22;opacity:.85')
    return out + _brand(80, 1262, 'color:var(--dk)')


def _sticker(s):
    out = _b(0, 0, WIDTH, HEIGHT, 'background-image:radial-gradient(var(--fg) 3px,#0000 4px);background-size:45px 45px;opacity:.16')
    out += _brand(90, 80)
    out += '<div style="left:100px;top:170px;width:880px;height:' + ('640' if s['hero'] else '890') + 'px;background:var(--pa);transform:rotate(-2.4deg);box-shadow:0 26px 50px #0004;color:var(--ink)">'
    out += '<div class="abs" style="left:330px;top:-34px;width:220px;height:68px;background:var(--ac);opacity:.82"></div>'
    out += _f(s['h1'], 60, 60, 760, 470 if s['hero'] else 760, 116, 40, 'abs sa mid') + '</div>'
    if s['hero']:
        out += '<div style="left:330px;top:745px;width:670px;height:400px;background:var(--ac);transform:rotate(3.2deg);box-shadow:0 22px 44px #0004;color:var(--bg)">'
        out += _f(s['hero'], 40, 30, 590, 230 if s['label'] else 340, 280, 60, 'abs bl one mid', 'text-align:center')
        out += _f(s['label'], 40, 268, 590, 108, 38, 20, 'abs mid', 'text-align:center;font-weight:800;line-height:1.1') + '</div>'
    return out + _f(s['line'] or (not s['hero'] and s['label']) or 'Разбор в подписи', 90, 1195, 900, 100, 34, 20, '', 'font-weight:600;line-height:1.22')


def _chat(s):
    out = _b(0, 0, WIDTH, 150, 'background:#0002') + _b(70, 40, 70, 70, 'background:var(--ac);border-radius:50%') + _brand(165, 57)
    out += '<div style="left:70px;top:210px;width:860px;height:' + ('500' if s['hero'] else '720') + 'px;background:var(--pa);border-radius:56px 56px 56px 10px;color:var(--ink)">'
    out += _f(s['h1'], 60, 50, 740, 400 if s['hero'] else 620, 104, 38, 'abs mid', 'font-weight:700;line-height:1.12') + '</div>'
    if s['hero']:
        out += '<div style="left:250px;top:750px;width:760px;height:390px;background:var(--ac);border-radius:56px 56px 10px 56px;color:var(--bg)">'
        out += _f(s['hero'], 50, 30, 660, 225 if s['label'] else 330, 260, 60, 'abs bl one mid')
        out += _f(s['label'], 50, 262, 660, 100, 40, 20, 'abs', 'font-weight:700;line-height:1.14') + '</div>'
    else:
        dots = ''.join(f'<i class="abs" style="left:{60 + k * 62}px;top:50px;width:38px;height:38px;border-radius:50%;background:var(--bg);opacity:{.4 + k * .25}"></i>' for k in range(3))
        out += f'<div style="left:720px;top:975px;width:290px;height:138px;background:var(--ac);border-radius:56px 56px 10px 56px">{dots}</div>'
    return out + _f(s['line'] or (not s['hero'] and s['label']) or 'Разбор в подписи', 70, 1185, 940, 110, 36, 22, '', 'line-height:1.25;font-weight:500')


def _shapes(s):
    out = _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa)')
    out += _b(540, 0, 540, 540, 'background:var(--bg);border-radius:0 0 0 540px') + _b(0, 0, 270, 270, 'background:var(--ac);border-radius:0 0 270px 0')
    out += _b(270, 270, 270, 270, 'background:var(--dk);border-radius:50%') + _b(0, 270, 270, 270, 'background:repeating-linear-gradient(45deg,var(--ink) 0 8px,#0000 8px 27px)')
    ink = 'color:var(--ink);'
    if s['hero']:
        out += _f(s['hero'], 60, 570, 960, 250, 300, 70, 'bl one mid', 'color:var(--dk)')
        out += _f(s['label'], 60, 826, 960, 84, 38, 22, '', ink + 'font-weight:700;line-height:1.12')
        out += _f(s['h1'], 60, 925, 960, 240, 86, 32, 'sa', ink)
    else:
        out += _f(s['h1'], 60, 590, 960, 560, 130, 40, 'sa', ink)
    out += _f(s['line'] or (not s['hero'] and s['label']), 60, 1172, 960, 70, 30, 18, '', ink + 'line-height:1.15;opacity:.85')
    return out + _brand(60, 1268, 'color:var(--dk)')


def _marker(s):
    words = s['h1'].split()
    k = max(1, len(words) - 2) if len(words) > 2 else 0
    while k and len(words[k - 1]) < 4:      # предлоги и союзы не отрываем от выделенных слов
        k -= 1
    text = _e(' '.join(words[:k])) + (' ' if k else '') + f'<em>{_e(" ".join(words[k:]))}</em>'
    css = 'color:var(--ink);font-weight:800;letter-spacing:-.02em;line-height:1.2;text-wrap:wrap'
    out = _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa)')
    out += '<style>.mk em{font-style:normal;background:linear-gradient(101deg,#0000 .5%,var(--hl) 2% 97%,#0000 99%);-webkit-box-decoration-break:clone;padding:0 .14em;margin:0 -.14em}</style>'
    out += _brand(80, 76, 'color:var(--dk)')
    out += _f(text, 80, 170, 940, 520 if s['hero'] else 850, 150, 42, 'mk', css, raw=True)
    if s['hero']:
        out += _b(80, 730, 14, 400, 'background:var(--dk)')
        out += _f(s['hero'], 130, 720, 880, 280, 330, 70, 'bl one mid', 'color:var(--dk)')
        out += _f(s['label'], 130, 1015, 880, 115, 44, 24, '', 'color:var(--ink);font-weight:700;line-height:1.15')
    return out + _f(s['line'] or (not s['hero'] and s['label']) or 'Разбор в подписи', 80, 1175, 920, 110, 36, 22, '', 'color:var(--ink);line-height:1.25;opacity:.85')


def _board(s):
    out = _b(0, 0, WIDTH, HEIGHT, 'background:#15171c') + _brand(70, 70, 'color:var(--lit)') + _b(70, 130, 940, 4, 'background:#ffffff30')
    out += _f(s['h1'], 70, 175, 940, 480 if s['hero'] else 830, 112, 38, 'mo', 'color:#f4f1e8;font-weight:700;text-transform:uppercase;line-height:1.16')
    if s['hero']:
        chars = s['hero'].upper()
        w = min(170, (940 - 10 * (len(chars) - 1)) // max(1, len(chars)))
        h = min(260, int(w * 1.75))
        cells = ''.join(f'<i class="abs bl" style="font-style:normal;left:{i * (w + 10)}px;top:0;width:{w}px;height:{h}px;border-radius:10px;background:linear-gradient(#2b2e36 49.4%,#000 49.4% 50.6%,#23262d 50.6%);'
                        f'color:var(--lit);font-size:{int(min(h * .86, w * (1.08 if set(chars) & set('%→№МЖШЩЮ₸') else 1.5)))}px;line-height:{h}px;text-align:center">{_e(c)}</i>' for i, c in enumerate(chars))
        out += f'<div style="left:70px;top:{700 + (260 - h) // 2}px;width:940px;height:{h}px">{cells}</div>'
        out += _f(s['label'], 70, 995, 940, 120, 44, 24, '', 'color:#f4f1e8;font-weight:700;line-height:1.15')
    else:
        out += ''.join(_b(70 + i * 95, 1040, 85, 85, 'border-radius:8px;background:linear-gradient(#2b2e36 49%,#000 49% 51%,#23262d 51%)') for i in range(10))
    return out + _f(s['line'] or (not s['hero'] and s['label']) or 'Разбор в подписи', 70, 1170, 940, 110, 34, 22, 'mo', 'color:#b9bcc4')


def _ticket(s):
    hole = 'radial-gradient(circle 44px at 0 {y}px,#0000 98%,#000) left/51% 100% no-repeat,radial-gradient(circle 44px at 100% {y}px,#0000 98%,#000) right/51% 100% no-repeat'
    cut = 640 if s['hero'] else 830
    out = f'<div style="left:80px;top:90px;width:920px;height:1170px;background:var(--pa);border-radius:34px;color:var(--ink);-webkit-mask:{hole.format(y=cut)}">'
    out += f'<div class="abs" style="left:0;top:0;width:920px;height:120px;background:var(--dk)"></div><div class="abs mark" style="left:60px;top:43px;color:#fff">{_e(LABEL)}</div>'
    out += _f(s['h1'], 60, 155, 800, cut - 195, 120, 38, 'abs sa mid')
    out += f'<div class="abs" style="left:70px;top:{cut - 3}px;width:780px;border-top:6px dotted var(--ink);opacity:.5"></div>'
    if s['hero']:
        out += _f(s['hero'], 60, cut + 35, 800, 230, 270, 60, 'abs bl one mid', 'color:var(--dk)')
        out += _f(s['label'], 60, cut + 280, 800, 100, 40, 22, 'abs', 'font-weight:700;line-height:1.15')
        out += _f(s['line'], 60, cut + 395, 800, 100, 32, 20, 'abs', 'line-height:1.22;opacity:.85')
    else:
        out += _f(s['line'] or s['label'] or 'Разбор в подписи', 60, cut + 50, 800, 220, 50, 24, 'abs mid', 'font-weight:600;line-height:1.2')
    return out + '</div>'


def _diagonal(s):
    out = _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa);clip-path:polygon(0 0,100% 0,100% 47%,0 62%)') if s['hero'] else \
        _b(0, 0, WIDTH, HEIGHT, 'background:var(--pa);clip-path:polygon(0 0,100% 0,100% 70%,0 86%)')
    out += _brand(80, 76, 'color:var(--dk)')
    if s['hero']:
        out += _f(s['h1'], 80, 150, 920, 455, 130, 42, 'bl', 'color:var(--ink)')
        out += _f(s['hero'], 80, 850, 920, 230, 290, 70, 'bl one mid', 'color:var(--ac);text-align:right')
        out += _f(s['label'], 80, 1085, 920, 90, 42, 22, '', 'font-weight:700;line-height:1.12;text-align:right')
        return out + _f(s['line'], 80, 1190, 920, 90, 32, 20, '', 'line-height:1.22;text-align:right;opacity:.9')
    out += _f(s['h1'], 80, 160, 920, 760, 190, 48, 'bl', 'color:var(--ink)')
    return out + _f(s['line'] or s['label'] or 'Разбор в подписи', 280, 1190, 720, 100, 38, 22, 'end', 'font-weight:600;line-height:1.2;text-align:right')


DRAW = {'poster': _poster, 'receipt': _receipt, 'stamp': _stamp, 'news': _news, 'giant': _giant, 'sticker': _sticker,
        'chat': _chat, 'shapes': _shapes, 'marker': _marker, 'board': _board, 'ticket': _ticket, 'diagonal': _diagonal}


def clean_fields(fields):
    """Тексты обложки из формы: строки в пределах длины, заголовок обязателен."""
    if not isinstance(fields, dict) or set(fields) - set(FIELDS):
        raise ValueError('На обложке меняются заголовок, число, подпись и строка внизу')
    out = {}
    for key, limit in FIELDS.items():
        value = fields.get(key) or ''
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError({'h1': 'Заголовок обложки', 'hero': 'Большое число', 'label': 'Подпись', 'line': 'Строка внизу'}[key] + f': до {limit} знаков')
        out[key] = re.sub(r'[ \t\r\f\v]+', ' ', value).strip() if key != 'hero' else re.sub(r'\s+', ' ', value).strip()
    if not clean_title(out['h1']):
        raise ValueError('Заголовок обложки не может быть пустым')
    return out


def clean_spec(spec):
    if not isinstance(spec, dict) or spec.get('layout') not in LAYOUTS or spec.get('palette') not in PALETTES:
        raise ValueError('Неизвестный вариант обложки')
    return {'layout': spec['layout'], 'palette': spec['palette'], **clean_fields({k: v for k, v in spec.items() if k not in ('layout', 'palette')})}


def variants(seed, fields, page=0, recent=()):
    """Девять вариантов страницы: образы не повторяются, недавно использованные в ленте идут последними."""
    if type(page) is not int or not 0 <= page < 1000:
        raise ValueError('Неверная страница вариантов')
    rank = lambda x: hashlib.sha1(f'{seed}|{x}'.encode()).hexdigest()
    recent = list(recent)[:len(LAYOUTS) - 4]
    order = sorted(LAYOUTS, key=lambda k: (k in recent, rank(k)))
    colours = sorted(PALETTES, key=rank)
    out = []
    for n in range(page * PAGE, (page + 1) * PAGE):
        turn, i = divmod(n, len(order))
        out.append({'layout': order[i], 'palette': colours[(i + turn * 3 + i // len(colours)) % len(colours)], **fields})
    return out


def cover_html(spec):
    bg, fg, ac, pa, ink, dk = PALETTES[spec['palette']]
    light = spec['palette'] in ('lemon', 'sky', 'rose')
    hl = ac if not light and spec['palette'] != 'night' else '#ffd95a'
    return (f'<section class="c" style="--bg:{bg};--fg:{fg};--ac:{ac};--pa:{pa};--ink:{ink};--dk:{dk};--hl:{hl};--lit:{"#ffc933" if light else ac}">'
            + DRAW[spec['layout']](spec) + '</section>')


def _shoot(body, width, height, scale, quality):
    if not Path(CHROME).is_file():
        raise ValueError('Для обложки нужен Google Chrome')
    doc = f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><style>{CSS}</style></head><body>{body}{FIT}</body></html>'
    with tempfile.TemporaryDirectory() as tmp:
        page, png, out = (Path(tmp) / n for n in ('c.html', 'c.png', 'c.jpg'))
        page.write_text(doc, encoding='utf-8')
        try:
            subprocess.run([CHROME, '--headless=new', '--disable-gpu', '--hide-scrollbars', f'--user-data-dir={tmp}/profile', '--no-first-run',
                            f'--force-device-scale-factor={scale}', f'--window-size={width},{height}', f'--screenshot={png}', page.as_uri()],
                           check=True, capture_output=True, timeout=60)
            subprocess.run(['/usr/bin/sips', '-z', str(height), str(width), '-s', 'format', 'jpeg', '-s', 'formatOptions', str(quality), str(png), '--out', str(out)],
                           check=True, capture_output=True, timeout=30)
            return out.read_bytes()
        except (OSError, subprocess.SubprocessError):
            raise ValueError('Обложка не нарисовалась, попробуйте ещё раз') from None


# ---------- обложка поста ----------
# У поста хранятся: cover_spec (выбранное описание), cover_title (заголовок поста при выборе) и cover_before
# (прежняя обложка: файл серии или None, если её рисовали по заголовку). Сам файл идёт обычным путём своих обложек.

FOLDER = 'oblozhki'


def form(title, spec=None, params=None):
    """Чем заполнить форму: выбранная обложка, плакат серии или заголовок поста."""
    if spec:
        return {k: spec.get(k, '') for k in FIELDS}
    p = params or {}
    bar = p.get('kind') == 'bar'
    got = {'h1': p.get('h1') or clean_title(title), 'hero': p.get('b' if bar else 'hero') or '',
           'label': p.get('b_label' if bar else 'label') or '', 'line': p.get('line') or ''}
    return {k: str(v)[:FIELDS[k]].strip() for k, v in got.items()}


def is_auto(style):
    """«образ:палитра» — обложка, которую новый пост получает сам, без числа и подписей."""
    layout, _, palette = style.partition(':') if isinstance(style, str) else ('', '', '')
    return layout in LAYOUTS and palette in PALETTES


def render_auto(title, style):
    layout, _, palette = style.partition(':')
    return render({'layout': layout, 'palette': palette, 'h1': title, 'hero': '', 'label': '', 'line': ''})


def used(store, skip=None):
    """(образ, палитра) последних обложек ленты, новые первыми: и выбранные автором, и назначенные сами."""
    import json
    rows = []
    with store.connect() as con:
        posts = [(m, m.get('pick') or {}, 'cover') for m in (json.loads(r[0]) for r in con.execute('SELECT data FROM materials'))]
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='personal_posts'").fetchone():
            posts += [(m, m, 'cover_style') for m in (json.loads(r[0]) for r in con.execute('SELECT data FROM personal_posts'))]
    for m, at, key in posts:
        if m['id'] == skip:
            continue
        spec = at.get('cover_spec')
        if spec:
            rows.append((m.get('updated_at') or '', spec['layout'], spec['palette']))
        elif is_auto(at.get(key)):
            rows.append((m.get('updated_at') or '', *at[key].split(':')))
    return [(layout, palette) for _, layout, palette in sorted(rows, reverse=True)]


def recent(store, skip=None):
    """Образы последних обложек ленты без повторов: в вариантах они идут последними."""
    return list(dict.fromkeys(layout for layout, _ in used(store, skip)))


def assign(seed, last, liked=()):
    """Обложка нового поста: образ не из шести последних, цвет не из четырёх последних; сначала подходящие манере."""
    rank = lambda x: hashlib.sha1(f'{seed}|{x}'.encode()).hexdigest()
    layouts, colours = [x[0] for x in last[:6]], [x[1] for x in last[:4]]
    layout = min(LAYOUTS, key=lambda k: (k in layouts, k not in liked, rank(k)))
    return layout + ':' + min(PALETTES, key=lambda k: (k in colours, rank(k)))


def options(store, id, data):
    """Лист вариантов для окна выбора: одна картинка 3×3 и описания к ней."""
    import base64
    specs = variants(id, clean_fields(data.get('fields')), data.get('page', 0), recent(store, id))
    return {'sheet': 'data:image/jpeg;base64,' + base64.b64encode(sheet(specs)).decode(), 'specs': specs,
            'names': [LAYOUTS[s['layout']] for s in specs]}


def chosen(store, id, current, title, spec):
    """Нарисовать выбранное и вернуть поля поста. current — нынешние поля (cover_file, cover_spec, cover_before)."""
    from .series import files_dir
    spec = clean_spec(spec)
    jpeg = render(spec)
    rel = f'{FOLDER}/{id}-{hashlib.sha256(jpeg).hexdigest()[:10]}.jpg'
    path = files_dir(store) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg)
    return {'cover_file': rel, 'cover_spec': spec, 'cover_title': title,
            'cover_before': current.get('cover_before') if current.get('cover_spec') else current.get('cover_file')}


def render(spec):
    """Готовая обложка 1080×1350, JPEG."""
    return _shoot(cover_html(spec), WIDTH, HEIGHT, 2, 92)


def sheet(specs):
    """Лист вариантов 3×3 одной картинкой: один запуск Chrome вместо девяти."""
    w, h = WIDTH // 3, HEIGHT // 3
    cells = ''.join(f'<div style="position:absolute;left:{i % 3 * w}px;top:{i // 3 * h}px;width:{w}px;height:{h}px;overflow:hidden">'
                    f'<div style="width:{WIDTH}px;height:{HEIGHT}px;transform:scale({1 / 3});transform-origin:0 0">{cover_html(s)}</div></div>' for i, s in enumerate(specs))
    return _shoot(cells, WIDTH, HEIGHT, 2, 86)
